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

HEAD, BASE, MERGE, PRIOR_SRC, CALLER = ("1" * 40, "2" * 40, "3" * 40, "4" * 40, "5" * 40)
NEW_DIGEST, OLD_DIGEST = "sha256:" + "a" * 64, "sha256:" + "b" * 64
PR = 4321


def generic_fixture():
    manifest, snapshot, prior = fixture()
    manifest.update({
        "promotion_pr": PR, "head_sha": HEAD, "source_sha": HEAD,
        "api_digest": NEW_DIGEST, "prior_api_digest": OLD_DIGEST,
        "prior_source_sha": PRIOR_SRC,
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
                     "prior_tags": {PRIOR_SRC}})
    prior["containerDefinitions"][0]["image"] = rollout.API_REPOSITORY + "@" + OLD_DIGEST
    return manifest, snapshot, prior


def github(overrides=None, files=None, checks="success", span_status="ahead",
           main_status="ahead", parents=None, trees=("t", "t")):
    pr = {"state": "closed", "merged": True, "merge_commit_sha": MERGE,
          "base": {"ref": "main", "sha": BASE}, "head": {"sha": HEAD}, **(overrides or {})}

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
            return {"status": span_status, "total_commits": 7,
                    "files": [{"filename": f} for f in (files or ["apps/api/app/x.py"])]}
        if "/check-runs" in path:
            return {"total_count": 2, "check_runs": [
                {"name": n, "head_sha": HEAD, "status": "completed", "conclusion": checks, "id": 1}
                for n in ("Architecture Governance", "pr-qa / Pull Request Quality Assurance")]}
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
            "checks": dict(checks="failure"),
            "truncated": dict(files=[f"apps/api/app/f{i}.py" for i in range(300)]),
        }
        for name, kw in cases.items():
            with self.assertRaises(rollout.UnsafeRollout, msg=name):
                self.verify(**kw)


class NoPerReleaseCodeTests(unittest.TestCase):
    def test_no_release_number_or_sha_is_added_for_generic_releases(self):
        text = (ROOT / "scripts/fieldzilla-production/api_only_runner.py").read_text()
        self.assertNotIn(str(PR), text)


if __name__ == "__main__":
    unittest.main()
