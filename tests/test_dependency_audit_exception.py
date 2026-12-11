from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pr-qa"))

from adapters.base import FAIL, WARNING, CommandOutcome, PRContext
from adapters.dependency_audit_exception import (
    EXCEPTION_FILES,
    MAX_WINDOW,
    _timestamp,
    evaluate_composer_audit_exception,
    evaluate_trivy_exception,
)
from adapters.docker import DockerAdapter
from adapters.php import PhpAdapter

KEY = ("Synergie-ITCI/LoginSSO", 18)


class DependencyAuditExceptionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        self.policy = Path(self.temp.name) / "policy"
        self.policy.mkdir()
        self.record = json.loads(EXCEPTION_FILES[KEY].read_text())
        for name in self.record["dependency_sha256"]:
            (self.repo / name).write_text(f"fixture {name}")
        self.record["dependency_sha256"] = {
            name: hashlib.sha256((self.repo / name).read_bytes()).hexdigest() for name in self.record["dependency_sha256"]
        }
        evidence = self.policy / self.record["evidence_file"]
        evidence.write_text("fixture evidence")
        self.record["evidence_sha256"] = hashlib.sha256(evidence.read_bytes()).hexdigest()
        self.now = _timestamp(self.record["expires_at"]) - timedelta(days=1)
        self.trivy_report = {"Results": [
            {"Target": t, "Vulnerabilities": [
                {"PkgName": item["package"], "VulnerabilityID": item["id"]}
                for item in self.record["trivy_findings"] if item["target"] == t
            ]} for t in sorted({item["target"] for item in self.record["trivy_findings"]})
        ]}
        self.composer_report = {"advisories": {}, "abandoned": []}
        for item in self.record["composer_advisories"]:
            self.composer_report["advisories"].setdefault(item["package"], []).append({"advisoryId": item["id"]})

    def ctx(self, *, repository="Synergie-ITCI/LoginSSO", number=18, base="Development", head=None, changed=None):
        return PRContext(
            repo=self.repo, config={}, policy={}, changed_files=changed or ["app/Http/Kernel.php"],
            event={"repository": {"full_name": repository},
                   "pull_request": {"number": number, "head": {"sha": head or self.record["head_sha"]}, "base": {"ref": base}}},
        )

    def run_with(self, func, ctx, *args, record=None, now=None, git_head=None, trivy=None):
        record = self.record if record is None else record
        exception_file = self.policy / "record.json"
        exception_file.write_text(json.dumps(record))

        def run(args, cwd=None):
            if args[:3] == ["git", "rev-parse", "HEAD"]:
                return CommandOutcome("git", str(cwd), 0, (git_head or self.record["head_sha"]) + "\n")
            if args[:2] == ["trivy", "fs"]:
                return CommandOutcome("trivy", str(cwd), 0, json.dumps(self.trivy_report if trivy is None else trivy))
            raise AssertionError(args)

        ctx.run = run
        with patch.dict("adapters.dependency_audit_exception.EXCEPTION_FILES", {KEY: exception_file}), \
             patch("adapters.dependency_audit_exception._now", return_value=now or self.now):
            return func(ctx, *args)

    def composer(self, ctx=None, report=None, **kwargs):
        outcome = CommandOutcome("composer audit", str(self.repo), 1, json.dumps(self.composer_report if report is None else report))
        return self.run_with(evaluate_composer_audit_exception, ctx or self.ctx(), self.repo, outcome, **kwargs)

    def trivy(self, ctx=None, **kwargs):
        outcome = CommandOutcome("trivy", str(self.repo), 1)
        return self.run_with(evaluate_trivy_exception, ctx or self.ctx(), outcome, **kwargs)

    # The record itself
    def test_record_is_bounded_to_pr_18_into_development_and_excludes_production(self):
        record = json.loads(EXCEPTION_FILES[KEY].read_text())
        self.assertEqual(("Synergie-ITCI/LoginSSO", 18, "Development"), (record["repository"], record["pr"], record["base_ref"]))
        self.assertIs(True, record["production_excluded"])
        self.assertLessEqual(_timestamp(record["expires_at"]) - _timestamp(record["issued_at"]), MAX_WINDOW)
        self.assertLessEqual(_timestamp(record["remediation_deadline"]), _timestamp(record["expires_at"]))
        evidence = EXCEPTION_FILES[KEY].with_name(record["evidence_file"])
        self.assertEqual(record["evidence_sha256"], hashlib.sha256(evidence.read_bytes()).hexdigest())
        self.assertTrue(any(item["severity"] == "critical" for item in record["composer_advisories"]))

    # Accepted only inside every boundary
    def test_recorded_findings_become_visible_warnings(self):
        for result in (self.composer(), self.trivy()):
            self.assertIsNotNone(result)
            self.assertEqual(WARNING, result.status)
            self.assertIn("Not valid for production", result.message)
        report = json.loads((self.repo / "pr-qa-results/dependency-exception-trivy.json").read_text())
        self.assertTrue(report["production_excluded"])

    def test_subset_of_recorded_findings_is_accepted(self):
        report = {"advisories": {"laravel/framework": self.composer_report["advisories"]["laravel/framework"][:1]}, "abandoned": []}
        self.assertIsNotNone(self.composer(report=report))

    def test_other_repository_pr_or_branch_is_refused(self):
        for ctx in (self.ctx(repository="Synergie-ITCI/other"), self.ctx(number=19), self.ctx(base="Main"), self.ctx(base="Staging")):
            self.assertIsNone(self.composer(ctx=ctx))
            self.assertIsNone(self.trivy(ctx=ctx))

    def test_other_head_is_refused(self):
        self.assertIsNone(self.composer(ctx=self.ctx(head="0" * 40)))
        self.assertIsNone(self.trivy(git_head="1" * 40))

    def test_changed_or_edited_dependency_files_are_refused(self):
        self.assertIsNone(self.composer(ctx=self.ctx(changed=["composer.lock"])))
        self.assertIsNotNone(self.composer(ctx=self.ctx(changed=["composer.json"])))  # pinned by digest instead
        self.assertIsNone(self.composer(record=dict(self.record, unchanged_in_pr=[])))
        (self.repo / "composer.lock").write_text("edited")
        self.assertIsNone(self.trivy())

    def test_expired_or_not_yet_issued_window_is_refused(self):
        self.assertIsNone(self.composer(now=_timestamp(self.record["expires_at"])))
        self.assertIsNone(self.trivy(now=_timestamp(self.record["issued_at"]) - timedelta(seconds=1)))

    def test_window_longer_than_the_limit_is_refused(self):
        record = dict(self.record, expires_at=(_timestamp(self.record["issued_at"]) + MAX_WINDOW + timedelta(days=1)).isoformat())
        self.assertIsNone(self.composer(record=record))

    def test_production_base_or_missing_exclusion_is_refused(self):
        self.assertIsNone(self.composer(record=dict(self.record, production_excluded=False)))
        for branch in ("Main", "main", "production"):
            self.assertIsNone(self.trivy(ctx=self.ctx(base=branch), record=dict(self.record, base_ref=branch)))

    def test_missing_approval_fields_are_refused(self):
        for field in ("approver", "remediation_owner", "approval_reference"):
            self.assertIsNone(self.composer(record=dict(self.record, **{field: " "})))

    def test_tampered_evidence_is_refused(self):
        (self.policy / self.record["evidence_file"]).write_text("changed")
        self.assertIsNone(self.composer())

    def test_new_advisory_keeps_the_gate_failing(self):
        report = json.loads(json.dumps(self.composer_report))
        report["advisories"]["laravel/framework"].append({"advisoryId": "PKSA-new0-0000-0000"})
        self.assertIsNone(self.composer(report=report))

    def test_abandoned_package_keeps_the_gate_failing(self):
        self.assertIsNone(self.composer(report=dict(self.composer_report, abandoned={"some/package": None})))

    def test_new_trivy_finding_or_new_file_keeps_the_gate_failing(self):
        extra = json.loads(json.dumps(self.trivy_report))
        extra["Results"][0]["Vulnerabilities"].append({"PkgName": "laravel/framework", "VulnerabilityID": "CVE-2099-0001"})
        self.assertIsNone(self.trivy(trivy=extra))
        other_file = {"Results": [{"Target": "package-lock.json", "Vulnerabilities": [{"PkgName": "x", "VulnerabilityID": self.record["trivy_findings"][0]["id"]}]}]}
        self.assertIsNone(self.trivy(trivy=other_file))

    def test_trivy_secret_finding_keeps_the_gate_failing(self):
        report = json.loads(json.dumps(self.trivy_report))
        report["Results"].append({"Target": ".env", "Secrets": [{"RuleID": "aws-access-key-id"}]})
        self.assertIsNone(self.trivy(trivy=report))

    def test_passing_or_skipped_scans_are_not_touched(self):
        self.assertIsNone(evaluate_trivy_exception(self.ctx(), CommandOutcome("trivy", ".", 0)))
        self.assertIsNone(evaluate_composer_audit_exception(self.ctx(), self.repo, CommandOutcome("composer", ".", 1, skipped=True)))

    # Adapter wiring
    def test_adapters_still_fail_without_an_exception(self):
        ctx = self.ctx(repository="Synergie-ITCI/other")
        ctx.run = lambda args, cwd=None: CommandOutcome(" ".join(args), str(cwd), 1, "{}")
        with patch("adapters.docker.command_exists", return_value=True):
            self.assertEqual(FAIL, DockerAdapter().dependencies(ctx, [self.repo])[0].status)
        (self.repo / "composer.json").write_text(json.dumps({"require": {"laravel/framework": "^9"}}))
        (self.repo / "composer.lock").write_text(json.dumps({"packages": [{"name": "laravel/framework"}], "packages-dev": []}))
        with patch("adapters.php.command_exists", return_value=True):
            self.assertEqual(FAIL, PhpAdapter().dependencies(ctx, [self.repo])[0].status)

    def test_adapters_use_the_exception_when_it_applies(self):
        ctx = self.ctx()
        with patch("adapters.docker.command_exists", return_value=True), \
             patch("adapters.dependency_audit_exception._approved_manifest", return_value=self.record):
            def run(args, cwd=None):
                if args[:2] == ["trivy", "fs"] and "--exit-code" in args:
                    return CommandOutcome("trivy", str(cwd), 1)
                return CommandOutcome("trivy", str(cwd), 0, json.dumps(self.trivy_report))
            ctx.run = run
            self.assertEqual(WARNING, DockerAdapter().dependencies(ctx, [self.repo])[0].status)


if __name__ == "__main__":
    unittest.main()
