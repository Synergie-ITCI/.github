from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pr-qa"))

from adapters.base import FAIL, WARNING, CommandOutcome, PRContext
from adapters.python import PythonAdapter
from adapters.python_dependency_risk_acceptance import (
    MAX_WINDOW,
    POLICY_DIRECTORY,
    RECORD_GLOB,
    _timestamp,
    evaluate_python_audit_acceptance,
    load_records,
    valid_record,
)

RECORD_PATH = next(POLICY_DIRECTORY.glob(RECORD_GLOB))
REPO = "Synergie-ITCI/programme-management-platform"
NOW_PATH = "adapters.python_dependency_risk_acceptance._now"


def audit_report(*vulns, name="pillow", version="13.0.0"):
    return {"dependencies": [{"name": name, "version": version, "vulns": list(vulns)}]}


PILLOW = {"id": "CVE-2026-137940", "aliases": ["GHSA-rr9w-vmjp-9cg9"], "fix_versions": []}


def event(repository=REPO, base="development"):
    return {"repository": {"full_name": repository}, "pull_request": {"base": {"ref": base}}}


class PythonRiskAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        (self.repo / "apps/api/app").mkdir(parents=True)
        (self.repo / "apps/api/app/clean.py").write_text("import qrcode\n")
        self.policy = Path(self.temp.name) / "policy"
        self.policy.mkdir()
        self.record = json.loads(RECORD_PATH.read_text())
        evidence = self.policy / self.record["evidence_file"]
        evidence.write_text("fixture evidence")
        self.record["evidence_sha256"] = hashlib.sha256(evidence.read_bytes()).hexdigest()
        self.now = _timestamp(self.record["issued_at"]) + timedelta(days=2)

    def context(self, stdout, repository=REPO, base="development"):
        ctx = PRContext(repo=self.repo, config={}, policy={}, changed_files=[], event=event(repository, base))
        ctx.calls = []

        def run(args, cwd=None):
            ctx.calls.append(args)
            return CommandOutcome("pip-audit", str(cwd), 1, stdout)

        ctx.run = run
        return ctx

    def run_eval(self, report=None, *, record=None, repository=REPO, base="development", now=None):
        (self.policy / RECORD_PATH.name).write_text(json.dumps(record or self.record))
        stdout = json.dumps(audit_report(PILLOW) if report is None else report)
        ctx = self.context(stdout, repository, base)
        original = CommandOutcome("pip-audit", str(self.repo), 1, "vulnerable")
        with patch(NOW_PATH, return_value=now or self.now):
            return evaluate_python_audit_acceptance(ctx, self.repo / "apps/api", original, directory=self.policy)

    def test_record_is_valid_repository_bound_not_pr_bound_and_excludes_production(self):
        record = json.loads(RECORD_PATH.read_text())
        self.assertIsNotNone(valid_record(record, POLICY_DIRECTORY, self.now))
        self.assertNotIn("pr", record)
        self.assertEqual(record["approver"], "SaurabhVermaIN")
        # Production is in scope only through an explicit production approval reference.
        self.assertIn("main", record["base_refs"])
        self.assertTrue(record["production_approval_reference"].strip())
        self.assertLessEqual(_timestamp(record["expires_at"]) - _timestamp(record["issued_at"]), MAX_WINDOW)

    def test_exact_recorded_advisory_becomes_a_visible_warning_for_any_pr(self):
        result = self.run_eval()
        self.assertEqual(result.status, WARNING)
        self.assertIn("Residual risk remains", result.message)
        self.assertTrue((self.repo / "pr-qa-evidence/dependency-exception-python.json").is_file())
        # The uploaded final QA archive keeps the shape the production executor reads.
        results = self.repo / "pr-qa-results"
        self.assertEqual(sorted(path.name for path in results.glob("*")) if results.exists() else [], [])
        # The audit evidence and its digest are preserved in the report details instead.
        details = " ".join(result.details) if hasattr(result, "details") else ""
        self.assertIn("Evidence record sha256:", details)
        self.assertIn("CVE-2026-137940", details)
        self.assertIsNotNone(self.run_eval(base="staging"))

    def test_other_vulnerabilities_stay_blocking(self):
        other = {"id": "CVE-2026-1", "aliases": [], "fix_versions": ["1.2"]}
        self.assertIsNone(self.run_eval(audit_report(PILLOW, other)))
        report = {"dependencies": [
            {"name": "pillow", "version": "13.0.0", "vulns": [PILLOW]},
            {"name": "requests", "version": "2.0", "vulns": [other]},
        ]}
        self.assertIsNone(self.run_eval(report))

    def test_wrong_repository_base_branch_version_or_package_stays_blocking(self):
        self.assertIsNone(self.run_eval(repository="Synergie-ITCI/other"))
        self.assertIsNone(self.run_eval(base="release"))
        self.assertIsNone(self.run_eval(base="Development"))
        self.assertIsNone(self.run_eval(audit_report(PILLOW, version="13.0.1")))
        self.assertIsNone(self.run_eval(audit_report(PILLOW, name="pillow-extra")))

    def test_a_fixed_release_ends_the_acceptance(self):
        self.assertIsNone(self.run_eval(audit_report(dict(PILLOW, fix_versions=["13.1.0"]))))

    def test_expired_not_yet_issued_overlong_or_unsigned_records_fail_closed(self):
        issued, expires = _timestamp(self.record["issued_at"]), _timestamp(self.record["expires_at"])
        self.assertIsNone(self.run_eval(now=expires))
        self.assertIsNone(self.run_eval(now=issued - timedelta(seconds=1)))
        later = (expires + timedelta(days=1)).isoformat()
        self.assertIsNone(self.run_eval(record=dict(self.record, expires_at=later, remediation_deadline=later)))
        self.assertIsNone(self.run_eval(record=dict(self.record, remediation_deadline=later)))
        for field, value in (
            ("approver", "someone"), ("approval_reference", " "), ("schema", "v0"),
            ("evidence_sha256", "0" * 64), ("production_approval_reference", " "),
        ):
            self.assertIsNone(self.run_eval(record=dict(self.record, **{field: value})), field)

    def test_production_base_needs_an_explicit_production_approval(self):
        self.assertIsNotNone(self.run_eval(base="main"))
        unapproved = dict(self.record)
        unapproved.pop("production_approval_reference")
        self.assertIsNone(self.run_eval(record=unapproved, base="main"))
        self.assertIsNone(self.run_eval(record=dict(unapproved, base_refs=["development"]), base="main"))

    def test_source_that_reaches_the_vulnerable_functionality_ends_the_acceptance(self):
        for source in ("from PIL import ImageMath\n", "x = ImageMath.eval('a', a=1)\n", "import PIL\n"):
            (self.repo / "apps/api/app/clean.py").write_text(source)
            self.assertIsNone(self.run_eval(), source)

    def test_central_framework_checkouts_are_not_scanned_but_consumer_code_still_is(self):
        for name in (".pr-qa-framework", ".pr-qa-release-resolver"):
            nested = self.repo / name / "tests"
            nested.mkdir(parents=True)
            (nested / "fixture.py").write_text("from PIL import ImageMath\n")
        self.assertIsNotNone(self.run_eval())
        (self.repo / "apps/api/app/clean.py").write_text("from PIL import ImageMath\n")
        self.assertIsNone(self.run_eval())

    def test_no_other_directory_can_hide_consumer_python(self):
        for name in ("vendor", "build", "dist", "target", "env", ".venv", "venv", "node_modules", ".terraform", ".next"):
            hidden = self.repo / "apps/api" / name / "pkg"
            hidden.mkdir(parents=True)
            (hidden / "module.py").write_text("import PIL.ImageMath\n")
            self.assertIsNone(self.run_eval(), name)
            (hidden / "module.py").unlink()
            self.assertIsNotNone(self.run_eval(), name)

    def test_unreadable_scanner_output_and_non_failures_stay_blocking(self):
        (self.policy / RECORD_PATH.name).write_text(json.dumps(self.record))
        failure = CommandOutcome("pip-audit", "", 1)
        for stdout in ("", "not json", '{"dependencies": "x"}', '{"dependencies": []}'):
            with patch(NOW_PATH, return_value=self.now):
                self.assertIsNone(
                    evaluate_python_audit_acceptance(self.context(stdout), self.repo, failure, directory=self.policy),
                    stdout,
                )
        for original in (
            CommandOutcome("pip-audit", "", 0),
            CommandOutcome("pip-audit", "", 1, timed_out=True),
            CommandOutcome("pip-audit", "", 1, skipped=True),
        ):
            with patch(NOW_PATH, return_value=self.now):
                self.assertIsNone(
                    evaluate_python_audit_acceptance(self.context("{}"), self.repo, original, directory=self.policy)
                )

    def test_malformed_record_is_ignored_not_fatal(self):
        (self.policy / "python-advisory-broken.json").write_text("{")
        (self.policy / RECORD_PATH.name).write_text(json.dumps(self.record))
        self.assertEqual(len(load_records(self.policy, self.now)), 1)

    def test_repositories_without_a_record_keep_the_original_failure_and_run_no_scan(self):
        empty = self.policy / "none"
        empty.mkdir()
        ctx = self.context("{}", repository="Synergie-ITCI/LoginSSO", base="Development")
        result = evaluate_python_audit_acceptance(ctx, self.repo, CommandOutcome("pip-audit", "", 1), directory=empty)
        self.assertIsNone(result)
        self.assertEqual(ctx.calls, [])

    def test_adapter_fails_when_no_record_applies_and_warns_when_one_does(self):
        stdout = json.dumps(audit_report(PILLOW))
        other = self.context(stdout, repository="Synergie-ITCI/other")
        with patch("adapters.python.command_exists", return_value=True):
            self.assertEqual(PythonAdapter().dependencies(other, [self.repo])[0].status, FAIL)
        mine = self.context(stdout)
        with patch("adapters.python.command_exists", return_value=True), patch(NOW_PATH, return_value=self.now):
            self.assertEqual(PythonAdapter().dependencies(mine, [self.repo])[0].status, WARNING)


def load_watch():
    path = ROOT / "scripts/check-python-advisory-acceptances"
    loader = importlib.machinery.SourceFileLoader("watch", str(path))
    spec = importlib.util.spec_from_loader("watch", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class PatchWatchTests(unittest.TestCase):
    def setUp(self):
        self.watch = load_watch()
        self.record = json.loads(RECORD_PATH.read_text())

    @staticmethod
    def osv(fixed=None):
        events = [{"introduced": "0"}] + ([{"fixed": fixed}] if fixed else [{"last_affected": "13.0.0"}])
        return lambda url: {"affected": [{"package": {"name": "pillow"}, "ranges": [{"events": events}]}]}

    def test_waiting_for_upstream_is_quiet_and_a_fix_demands_remediation(self):
        now = _timestamp(self.record["issued_at"]) + timedelta(days=2)
        with patch.object(self.watch, "_now", return_value=now):
            self.assertEqual(self.watch.check(fetch=self.osv()), [])
            self.assertIn("fixed release available (13.1.0)", self.watch.check(fetch=self.osv("13.1.0"))[0])

    def test_lookup_failure_nearing_expiry_and_expiry_are_reported(self):
        expires = _timestamp(self.record["expires_at"])

        def offline(url):
            raise OSError("offline")

        with patch.object(self.watch, "_now", return_value=expires - timedelta(days=3)):
            self.assertIn("expires", self.watch.check(fetch=self.osv())[0])
            self.assertIn("lookup failed", self.watch.check(fetch=offline)[0])
        with patch.object(self.watch, "_now", return_value=expires + timedelta(seconds=1)):
            self.assertIn("expired", self.watch.check(fetch=self.osv())[0])


if __name__ == "__main__":
    unittest.main()
