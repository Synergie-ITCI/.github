"""Generic API-only overlap: no per-PR entry; identity comes from evidence and live state."""

import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
import api_only_rollout as rollout  # noqa: E402
import api_only_runner as runner  # noqa: E402
from test_fieldzilla_pr1007_api_only import fixture  # noqa: E402

HEAD, BASE, MERGE, PRIOR_SRC, CALLER, WORKER_SRC = ("1" * 40, "2" * 40, "3" * 40, "4" * 40, "5" * 40, "6" * 40)
CONTEXTS = ("pr-qa / Pull Request Quality Assurance", "Architecture Governance",
            "Architecture Governance (code-level tenant filters, superuser)")
NEW_DIGEST, OLD_DIGEST = "sha256:" + "a" * 64, "sha256:" + "b" * 64
PR = 4321


def generic_fixture():
    manifest, snapshot, prior = fixture()
    manifest.update({
        "promotion_pr": PR, "head_sha": HEAD, "source_sha": HEAD,
        "api_digest": NEW_DIGEST, "prior_api_digest": OLD_DIGEST,
        "prior_source_sha": PRIOR_SRC, "worker_source_sha": WORKER_SRC,
        "admin_host": manifest["old_host"], "worker_host": manifest["new_host"],
    })
    snapshot["services"][rollout.API]["deploymentConfiguration"] = {
        "minimumHealthyPercent": 100, "maximumPercent": 200,
        "deploymentCircuitBreaker": {"enable": True, "rollback": True},
    }
    for name, prefix in ((rollout.API, "prior_api"), (rollout.ADMIN, "admin"), (rollout.WORKER, "worker")):
        snapshot["tasks"][name]["containers"][0]["imageDigest"] = manifest[f"{prefix}_digest"]
    snapshot["tasks"][rollout.WORKER]["containerInstanceArn"] = manifest["new_host"]
    snapshot.update({"candidate_tag": HEAD, "candidate_digest": NEW_DIGEST,
                     "prior_tags": {PRIOR_SRC}, "worker_tags": {WORKER_SRC},
                     "candidate_tags": {HEAD}})
    prior["containerDefinitions"][0]["image"] = rollout.API_REPOSITORY + "@" + OLD_DIGEST
    return manifest, snapshot, prior


def github(overrides=None, files=None, worker_files=None, checks=None, span_status="ahead",
           main_status="ahead", commits=7, parents=None, trees=("t", "t"), contexts=CONTEXTS):
    pr = {"state": "closed", "merged": True, "merge_commit_sha": MERGE,
          "base": {"ref": "main", "sha": BASE}, "head": {"sha": HEAD}, **(overrides or {})}
    default = {"id": 10, "head_sha": HEAD, "status": "completed", "conclusion": "success",
               "app": {"slug": "github-actions"}}
    runs = checks if checks is not None else [{**default, "name": n} for n in CONTEXTS]

    def listing(names):
        return [{"filename": f} for f in names]

    def api(path):
        if path.endswith(f"/pulls/{PR}"):
            return pr
        if f"/git/commits/{HEAD}" in path:
            return {"tree": {"sha": trees[0]}}
        if f"/git/commits/{MERGE}" in path:
            return {"tree": {"sha": trees[1]},
                    "parents": [{"sha": s} for s in (parents or [BASE, HEAD])]}
        if f"/compare/{MERGE}...{CALLER}" in path:
            return {"status": main_status}
        if f"/compare/{PRIOR_SRC}...{HEAD}" in path:
            # Real GitHub: one response, files only there, capped at 300; paging adds nothing.
            assert "page=" not in path and "per_page" not in path, path
            names = files or ["apps/api/app/modules/reporting/repository.py"]
            return {"status": span_status, "total_commits": commits, "files": listing(names[:300])}
        if f"/compare/{WORKER_SRC}...{HEAD}" in path:
            assert "page=" not in path and "per_page" not in path, path
            names = worker_files or ["apps/api/app/modules/reporting/repository.py"]
            return {"status": "ahead", "total_commits": 2, "files": listing(names[:300])}
        if path.endswith("/rules/branches/main"):
            return [{"type": "required_status_checks", "parameters": {"required_status_checks": [
                {"context": c} for c in contexts]}}]
        if "/check-runs" in path:
            page = int(path.rsplit("page=", 1)[1])
            return {"check_runs": runs[(page - 1) * 100: page * 100]}
        raise AssertionError(path)
    return api


class GenericManifestTests(unittest.TestCase):
    def test_valid_generic_release_passes_and_is_not_a_legacy_entry(self):
        manifest, snapshot, prior = generic_fixture()
        self.assertTrue(rollout.is_generic(manifest))
        rollout.validate_manifest(manifest)
        rollout.preflight(snapshot, manifest)
        request = rollout.api_task_request(prior, manifest)
        self.assertEqual(request["containerDefinitions"][0]["image"],
                         rollout.API_REPOSITORY + "@" + NEW_DIGEST)
        self.assertEqual(rollout.rollback_request(manifest)["taskDefinition"],
                         manifest["prior_api_task_definition"])
        self.assertEqual(rollout.protected_host(manifest, rollout.ADMIN), manifest["admin_host"])
        self.assertEqual(rollout.protected_host(manifest, rollout.WORKER), manifest["worker_host"])

    def test_malformed_or_inconsistent_manifests_are_rejected(self):
        manifest, _, _ = generic_fixture()
        bad = [("source_sha", "6" * 40), ("head_sha", "main"), ("prior_source_sha", HEAD),
               ("api_digest", OLD_DIGEST), ("api_digest", "latest"), ("admin_digest", None),
               ("admin_host", "arn:aws:ecs:ap-south-1:918870682888:container-instance/"
                              "fieldzilla-production/" + "9" * 32),
               ("promotion_pr", True), ("promotion_pr", -1)]
        for key, value in bad:
            with self.assertRaises(rollout.UnsafeRollout, msg=key):
                rollout.validate_manifest({**manifest, key: value})
        missing = dict(manifest)
        del missing["prior_source_sha"]
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.validate_manifest(missing)
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.validate_manifest({**manifest, "unexpected": 1})

    def test_legacy_releases_keep_their_exact_shape(self):
        manifest, _, _ = fixture()
        self.assertFalse(rollout.is_generic(manifest))
        with self.assertRaises(rollout.UnsafeRollout):
            rollout.validate_manifest({**manifest, **{"admin_host": manifest["old_host"]}})

    def test_live_state_must_match(self):
        manifest, snapshot, _ = generic_fixture()
        cases = []
        changed = copy.deepcopy(snapshot); changed["prior_tags"] = {"7" * 40}; cases.append(changed)
        changed = copy.deepcopy(snapshot); changed["worker_tags"] = {"7" * 40}; cases.append(changed)
        changed = copy.deepcopy(snapshot); changed["candidate_tags"] = {"7" * 40}; cases.append(changed)
        changed = copy.deepcopy(snapshot); changed["candidate_digest"] = "sha256:" + "c" * 64; cases.append(changed)
        changed = copy.deepcopy(snapshot); changed["candidate_tag"] = "8" * 40; cases.append(changed)
        changed = copy.deepcopy(snapshot)
        changed["tasks"][rollout.WORKER]["containerInstanceArn"] = manifest["old_host"]; cases.append(changed)
        changed = copy.deepcopy(snapshot)
        changed["tasks"][rollout.ADMIN]["containers"][0]["imageDigest"] = "sha256:" + "d" * 64; cases.append(changed)
        changed = copy.deepcopy(snapshot)
        changed["services"][rollout.API]["deploymentConfiguration"]["deploymentCircuitBreaker"]["enable"] = False
        cases.append(changed)
        changed = copy.deepcopy(snapshot)
        changed["services"][rollout.API]["deploymentConfiguration"]["minimumHealthyPercent"] = 0
        cases.append(changed)
        for index, case in enumerate(cases):
            with self.assertRaises(rollout.UnsafeRollout, msg=index):
                rollout.preflight(case, manifest)


class GenericSourceTests(unittest.TestCase):
    def verify(self, **kw):
        manifest, _, _ = generic_fixture()
        with patch.object(runner, "github_api", github(**kw)):
            runner.verify_source(manifest, CALLER)

    def test_exact_reviewed_merge_passes(self):
        self.verify()

    def test_every_evidence_failure_is_rejected(self):
        ok = {"id": 10, "head_sha": HEAD, "status": "completed", "conclusion": "success",
              "app": {"slug": "github-actions"}}
        def runs(**changes):
            rows = [{**ok, "name": n} for n in CONTEXTS]
            rows[0] = {**rows[0], **changes}
            return rows
        stale = runs() + [{**ok, "name": CONTEXTS[0], "id": 11, "status": "in_progress",
                           "conclusion": None}]
        failed_later = runs() + [{**ok, "name": CONTEXTS[1], "id": 11, "conclusion": "failure"}]
        old_fail_new_ok = [{**ok, "name": CONTEXTS[0], "id": 5, "conclusion": "failure"}] + runs(id=6)
        cases = {
            "unmerged": dict(overrides={"merged": False}),
            "open": dict(overrides={"state": "open"}),
            "wrong head": dict(overrides={"head": {"sha": "9" * 40}}),
            "not main": dict(overrides={"base": {"ref": "staging", "sha": BASE}}),
            "squash parent": dict(parents=[BASE]),
            "wrong parents": dict(parents=[HEAD, BASE]),
            "tree differs": dict(trees=("a", "b")),
            "not on main": dict(main_status="diverged"),
            "diverged source": dict(span_status="diverged"),
            "alembic": dict(files=["apps/api/alembic/versions/20261224_0111_x.py"]),
            "sql": dict(files=["apps/api/app/schema.sql"]),
            "migrations dir": dict(files=["db/migrations/1.py"]),
            "orm model": dict(files=["apps/api/app/modules/reporting/models.py"]),
            "orm model package": dict(files=["apps/api/app/modules/cases/models/base.py"]),
            "startup": dict(files=["apps/api/app/main.py"]),
            "core config": dict(files=["apps/api/app/core/config.py"]),
            "dependencies": dict(files=["apps/api/pyproject.toml"]),
            "image recipe": dict(files=["apps/api/Dockerfile"]),
            "queue contract not in worker": dict(worker_files=["apps/api/app/modules/outbox/handlers.py"]),
            "worker loop not in worker": dict(worker_files=["apps/api/app/worker/loop.py"]),
            "worker mapping": dict(worker_files=["apps/api/app/modules/outbox/models.py"]),
            "check failure": dict(checks=runs(conclusion="failure")),
            "tenant check missing": dict(checks=runs()[:2]),
            "check from another app": dict(checks=runs(app={"slug": "someone-else"})),
            "check for another head": dict(checks=runs(head_sha="9" * 40)),
            "newer pending run": dict(checks=stale),
            "newer failing run": dict(checks=failed_later),
            "older failure but newest ok still pending elsewhere": dict(
                checks=old_fail_new_ok + [{**ok, "name": CONTEXTS[2], "id": 12, "status": "queued",
                                           "conclusion": None}]),
            "policy unavailable": dict(contexts=()),
            "policy lacks governance": dict(contexts=("pr-qa / Pull Request Quality Assurance",)),
        }
        for name, kw in cases.items():
            with self.assertRaises(rollout.UnsafeRollout, msg=name):
                self.verify(**kw)

    def test_rename_away_from_a_protected_path_is_rejected(self):
        manifest, _, _ = generic_fixture()
        api = github()
        original = api

        def renamed(path):
            reply = original(path)
            if f"/compare/{PRIOR_SRC}...{HEAD}" in path:
                reply = {**reply, "files": [{"filename": "apps/api/app/x.py",
                                             "previous_filename": "apps/api/app/modules/a/models.py"}]}
            return reply
        with patch.object(runner, "github_api", renamed):
            with self.assertRaises(rollout.UnsafeRollout):
                runner.verify_source(manifest, CALLER)

    def test_truncated_or_capped_comparisons_are_rejected(self):
        # 299 files is complete; 300 or more may be cut off by GitHub's cap and is refused.
        self.verify(files=[f"apps/mobile/f{i}.ts" for i in range(299)])
        for count in (300, 301, 1000):
            with self.assertRaises(rollout.UnsafeRollout, msg=count):
                self.verify(files=[f"apps/mobile/f{i}.ts" for i in range(count)])
        # A migration hidden beyond the cap can never be missed because the list is refused.
        hidden = [f"apps/mobile/f{i}.ts" for i in range(300)] + ["apps/api/alembic/versions/x.py"]
        with self.assertRaises(rollout.UnsafeRollout):
            self.verify(files=hidden)
        for commits in (250, 251, None, True, "7"):
            with self.assertRaises(rollout.UnsafeRollout, msg=commits):
                self.verify(commits=commits)
        self.verify(commits=249)

    def test_malformed_file_list_is_rejected(self):
        manifest, _, _ = generic_fixture()
        api = github()

        def broken(path):
            reply = api(path)
            if f"/compare/{PRIOR_SRC}...{HEAD}" in path:
                reply = {**reply, "files": None}
            return reply
        with patch.object(runner, "github_api", broken):
            with self.assertRaises(rollout.UnsafeRollout):
                runner.verify_source(manifest, CALLER)


class NoPerReleaseCodeTests(unittest.TestCase):
    def test_no_release_number_or_sha_is_added_for_generic_releases(self):
        text = (ROOT / "scripts/fieldzilla-production/api_only_runner.py").read_text()
        self.assertNotIn(str(PR), text)


if __name__ == "__main__":
    unittest.main()
