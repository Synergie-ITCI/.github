from __future__ import annotations

import importlib.util
import sys
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "pr-qa" / "pr_qa.py"


def load_engine_module():
    spec = importlib.util.spec_from_file_location("pr_qa_engine_waiver_tests", ENGINE)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.path.insert(0, str(ENGINE.parent))
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


REPO = "Synergie-ITCI/scholarship-ops-intelligence"
PR_NUMBER = 14
HEAD_SHA = "a46f2a50a0fd3313665193a754b8a0bc460dee98"
AUTHORIZED_ACTOR = "SaurabhVermaIN"


class FindingWaiverTests(unittest.TestCase):
    def setUp(self):
        self.engine = load_engine_module()
        self.env = {"GITHUB_TOKEN": "fixture-token", "GITHUB_REPOSITORY": REPO}

    def make_ctx(self, repo_path: Path):
        return self.engine.PRContext(
            repo=repo_path,
            config={},
            policy={"emergency_override": {"authorized_actors": [AUTHORIZED_ACTOR]}},
            changed_files=[],
            event={"pull_request": {"number": PR_NUMBER, "head": {"sha": HEAD_SHA}}},
        )

    def make_results(self, status="FAIL", blocking=True):
        return [
            self.engine.CheckResult(
                gate="Deployment Risk",
                status=status,
                message="High-risk deployment change detected. Risk: HIGH.",
                details=["deploy/host/soi-host.sh: `ssh`"],
                score=20,
                blocking=blocking,
            )
        ]

    def waiver_comment(self, *, author=AUTHORIZED_ACTOR, repository=REPO, pr=PR_NUMBER,
                        commit=HEAD_SHA, gate="Deployment Risk", fingerprint=None,
                        expires=None, reason="Verified false positive: ssh keyword matched PR comment text and pre-existing unchanged code, no new SSH path introduced.",
                        comment_id=1):
        if expires is None:
            expires = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat().replace("+00:00", "Z")
        body = (
            "```pr-qa-finding-waiver\n"
            f"repository: {repository}\n"
            f"pr: {pr}\n"
            f"commit: {commit}\n"
            f"gate: {gate}\n"
            f"fingerprint: {fingerprint}\n"
            f"expires: {expires}\n"
            f"reason: {reason}\n"
            "```"
        )
        return {"id": comment_id, "user": {"login": author, "id": 999}, "body": body, "html_url": "https://example/comment"}

    def fingerprint_for(self, results, gate="Deployment Risk"):
        return self.engine.gate_finding_fingerprint(results, gate)

    def run_with_comments(self, ctx, results, comments):
        with mock.patch.dict(self.engine.os.environ, self.env, clear=False):
            with mock.patch.object(self.engine, "github_api_get", return_value=comments):
                with mock.patch.object(self.engine, "resolve_head_sha", return_value=HEAD_SHA):
                    return self.engine.apply_finding_waivers(ctx, results, {})

    def run_main_with_preflight_waiver(self, revoked=False):
        engine = self.engine
        raw = self.make_results()[0]
        waived = engine.CheckResult(gate=raw.gate, status=engine.WAIVED, message=raw.message,
                                    details=raw.details, blocking=False)
        tested = engine.CheckResult(gate='Tests', status='PASS', message='tests ran')
        args = SimpleNamespace(repo='/tmp', policy='/tmp/policy.json', publish_pr_status_comment=False,
                               detect_only=False, event_path='', base_ref='', head_ref='', detection_cache='',
                               static_only=False, technical_baseline_key_out='', technical_baseline_verify_out='',
                               repository_profile='', no_command_runs=False, command_timeout_minutes=1,
                               out='/tmp/report.json', technical_baseline_in='', technical_baseline_out='')
        waiver_inputs = []
        def apply_waiver(ctx, results, git_context):
            waiver_inputs.append(list(results))
            if len(waiver_inputs) == 2 and revoked:
                return results, [{'matched': False}]
            return [waived if r.gate == raw.gate else r for r in results], [{'matched': True}]
        def summarize(results, *unused):
            return {'overall_result': 'FAIL' if any(r.is_blocking_failure() for r in results) else 'PASS'}
        replacements = {
            'parse_args': lambda: args,
            'load_policy': lambda path: {},
            'RepositoryFileInventory': lambda repo: object(),
            'load_event': lambda path: {},
            'gather_git_context': lambda *a: {'changed_files': []},
            'load_effective_config': lambda *a: ({}, []),
            'apply_repository_profile_override': lambda *a: [],
            'detect_technologies_for_phase': lambda *a: {},
            'run_static_preflight': lambda *a: [raw],
            'apply_finding_waivers': apply_waiver,
            'load_reusable_technical_baseline': lambda *a: (False, []),
            'run_sandboxed_validation': lambda *a: [tested],
            'write_technical_baseline_if_passed': lambda *a: None,
            'run_governance': lambda *a: [],
            'summarize': summarize,
            'write_finding_waiver_audit': lambda *a: None,
            'write_emergency_override_audit': lambda *a: None,
            'write_reports': lambda *a: None,
        }
        with ExitStack() as stack:
            for name, replacement in replacements.items():
                stack.enter_context(mock.patch.object(engine, name, replacement))
            skipped = stack.enter_context(mock.patch.object(engine, 'add_phase_skips'))
            outcome = engine.main()
            skipped.assert_not_called()
        self.assertEqual(len(waiver_inputs), 2)
        self.assertEqual(waiver_inputs[0][0].status, 'FAIL')
        self.assertEqual(waiver_inputs[1][0].status, 'FAIL')
        self.assertEqual(waiver_inputs[1][1].gate, 'Tests')
        return outcome

    def test_waived_preflight_runs_tests_and_revalidates_comment(self):
        self.assertEqual(self.run_main_with_preflight_waiver(), 0)

    def test_revoked_preflight_waiver_fails_after_tests(self):
        self.assertEqual(self.run_main_with_preflight_waiver(revoked=True), 1)

    # 1. Valid scoped waiver: matches everything -> FAIL becomes WAIVED, not blocking.
    def test_valid_scoped_waiver_waives_only_named_gate(self):
        with mock.patch.object(self.engine, "run_git", return_value=HEAD_SHA):
            ctx = self.make_ctx(Path("/tmp"))
        results = self.make_results() + [self.engine.CheckResult(gate="Secrets", status="PASS", message="ok")]
        fp = self.fingerprint_for(results)
        comment = self.waiver_comment(fingerprint=fp)
        rewritten, records = self.run_with_comments(ctx, results, [comment])
        deployment = next(r for r in rewritten if r.gate == "Deployment Risk")
        secrets = next(r for r in rewritten if r.gate == "Secrets")
        self.assertEqual(deployment.status, self.engine.WAIVED)
        self.assertFalse(deployment.blocking)
        self.assertEqual(secrets.status, "PASS")
        self.assertTrue(records[0]["matched"])

    # 2. Invalid signature / unauthorized approver.
    def test_unauthorized_approver_rejected(self):
        ctx = self.make_ctx(Path("/tmp"))
        results = self.make_results()
        fp = self.fingerprint_for(results)
        comment = self.waiver_comment(author="random-user", fingerprint=fp)
        rewritten, records = self.run_with_comments(ctx, results, [comment])
        self.assertEqual(rewritten[0].status, "FAIL")
        self.assertFalse(records[0]["matched"])
        self.assertIn("not an authorized waiver approver", records[0]["rejection_reasons"][0])

    # 3. Wrong repository.
    def test_wrong_repository_rejected(self):
        ctx = self.make_ctx(Path("/tmp"))
        results = self.make_results()
        fp = self.fingerprint_for(results)
        comment = self.waiver_comment(repository="Synergie-ITCI/other-repo", fingerprint=fp)
        rewritten, records = self.run_with_comments(ctx, results, [comment])
        self.assertEqual(rewritten[0].status, "FAIL")
        self.assertFalse(records[0]["matched"])

    # 4. Wrong PR number.
    def test_wrong_pr_number_rejected(self):
        ctx = self.make_ctx(Path("/tmp"))
        results = self.make_results()
        fp = self.fingerprint_for(results)
        comment = self.waiver_comment(pr=999, fingerprint=fp)
        rewritten, records = self.run_with_comments(ctx, results, [comment])
        self.assertEqual(rewritten[0].status, "FAIL")
        self.assertFalse(records[0]["matched"])

    # 5. Changed commit after waiver was written.
    def test_changed_commit_rejected(self):
        ctx = self.make_ctx(Path("/tmp"))
        results = self.make_results()
        fp = self.fingerprint_for(results)
        comment = self.waiver_comment(commit="b" * 40, fingerprint=fp)
        rewritten, records = self.run_with_comments(ctx, results, [comment])
        self.assertEqual(rewritten[0].status, "FAIL")
        self.assertFalse(records[0]["matched"])

    # 6. Changed finding (new push alters details) invalidates the fingerprint.
    def test_changed_finding_invalidates_waiver(self):
        ctx = self.make_ctx(Path("/tmp"))
        original_results = self.make_results()
        fp = self.fingerprint_for(original_results)
        comment = self.waiver_comment(fingerprint=fp)
        changed_results = self.make_results()
        changed_results[0].details.append("deploy/host/new-file.sh: `ssh`")
        rewritten, records = self.run_with_comments(ctx, changed_results, [comment])
        self.assertEqual(rewritten[0].status, "FAIL")
        self.assertFalse(records[0]["matched"])
        self.assertIn("fingerprint", records[0]["rejection_reasons"][0])

    # 7. Expired waiver.
    def test_expired_waiver_rejected(self):
        ctx = self.make_ctx(Path("/tmp"))
        results = self.make_results()
        fp = self.fingerprint_for(results)
        expired = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        comment = self.waiver_comment(fingerprint=fp, expires=expired)
        rewritten, records = self.run_with_comments(ctx, results, [comment])
        self.assertEqual(rewritten[0].status, "FAIL")
        self.assertFalse(records[0]["matched"])
        self.assertTrue(any("expired" in r for r in records[0]["rejection_reasons"]))

    # 8. A matched waiver for one gate must never touch an unrelated, genuinely failing gate.
    def test_unrelated_genuine_failure_remains_fail(self):
        ctx = self.make_ctx(Path("/tmp"))
        deployment_results = self.make_results()
        unrelated = self.engine.CheckResult(gate="Secrets", status="FAIL", message="Real secret committed.", blocking=True)
        results = deployment_results + [unrelated]
        fp = self.fingerprint_for(results, "Deployment Risk")
        comment = self.waiver_comment(gate="Deployment Risk", fingerprint=fp)
        rewritten, records = self.run_with_comments(ctx, results, [comment])
        deployment = next(r for r in rewritten if r.gate == "Deployment Risk")
        secrets = next(r for r in rewritten if r.gate == "Secrets")
        self.assertEqual(deployment.status, self.engine.WAIVED)
        self.assertEqual(secrets.status, "FAIL")
        self.assertTrue(secrets.is_blocking_failure())

    # 9. Emergency Override regression: still audit-only, never changes status/overall/exit code.
    def test_emergency_override_still_audit_only_and_unaffected_by_waiver_code(self):
        ctx = self.make_ctx(Path("/tmp"))
        results = self.make_results()
        with mock.patch.object(self.engine, "run_git", return_value=HEAD_SHA):
            summary = self.engine.summarize(results, {}, ctx, {})
        args = type("Args", (), {"emergency_override_reason": "not a real emergency", "out": None})()
        with mock.patch.object(self.engine, "resolve_head_sha", return_value=HEAD_SHA), \
             mock.patch.object(self.engine, "emergency_override_path", return_value=Path("/tmp/does-not-write.json")):
            with mock.patch("pathlib.Path.write_text") as write_text, mock.patch("pathlib.Path.mkdir"):
                self.engine.write_emergency_override_audit(args, summary, results, ctx, {})
                self.assertTrue(write_text.called)
        self.assertEqual(results[0].status, "FAIL")
        self.assertTrue(results[0].is_blocking_failure())

    def test_repository_with_waivers_disabled_keeps_a_valid_comment_from_waiving(self):
        ctx = self.make_ctx(Path("/tmp"))
        ctx.policy["finding_waiver"] = {"disabled_repositories": [REPO]}
        results = self.make_results()
        comment = self.waiver_comment(fingerprint=self.fingerprint_for(results))
        rewritten, records = self.run_with_comments(ctx, results, [comment])
        self.assertEqual(rewritten[0].status, "FAIL")
        self.assertTrue(rewritten[0].is_blocking_failure())
        self.assertEqual(records, [])

    def test_shipped_policy_disables_comment_waivers_for_fieldzilla(self):
        import json
        policy = json.loads((Path(__file__).resolve().parents[1] / "policy" / "pr-qa-policy.json").read_text())
        self.assertIn("Synergie-ITCI/programme-management-platform",
                      policy["finding_waiver"]["disabled_repositories"])

    # 10. No waiver present at all: behaviour is unchanged (pass-through).
    def test_no_waiver_comment_present_is_pass_through(self):
        ctx = self.make_ctx(Path("/tmp"))
        results = self.make_results()
        rewritten, records = self.run_with_comments(ctx, results, [{"id": 2, "user": {"login": "someone"}, "body": "unrelated comment"}])
        self.assertEqual(rewritten[0].status, "FAIL")
        self.assertEqual(records, [])

    def test_gate_finding_fingerprint_is_stable_for_identical_results(self):
        results_a = self.make_results()
        results_b = self.make_results()
        self.assertEqual(self.fingerprint_for(results_a), self.fingerprint_for(results_b))

    def test_aggregate_status_reports_waived_honestly(self):
        waived = self.engine.CheckResult(gate="Deployment Risk", status=self.engine.WAIVED, message="waived", blocking=False)
        self.assertEqual(self.engine.aggregate_status([waived]), self.engine.WAIVED)


if __name__ == "__main__":
    unittest.main()
