"""Orchestration and entry-point boundaries; not AWS rehearsal evidence."""

import sys
import io
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(ROOT / "pr-qa"))
from application_runner import ContextBoundReceipt, execute_infrastructure, execute_production, github_api, preserve_recovery_manifest, validate
from pr_qa import parse_workflow_yaml


class RunnerTests(unittest.TestCase):
    def test_recovery_manifest_is_exact_private_and_exclusive(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = Path(folder) / "execution.jsonl"
            raw = b'{"scope":"production"}'
            path = preserve_recovery_manifest(raw, journal)
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                preserve_recovery_manifest(b"different", journal)
            self.assertEqual(path.read_bytes(), raw)

    def test_github_read_failure_names_only_bounded_path(self):
        failure = SimpleNamespace(returncode=1, stdout=b"", stderr=b"HTTP 502 private response body")
        output = io.StringIO()
        with patch("application_runner.subprocess.run", return_value=failure) as run, patch("application_runner.time.sleep"), redirect_stderr(output):
            with self.assertRaisesRegex(RuntimeError, "GitHub release evidence unavailable"):
                github_api("repos/Synergie-ITCI/.github/rulesets/25061784")
        self.assertEqual(run.call_count, 3)
        self.assertIn("repos/Synergie-ITCI/.github/rulesets/25061784", output.getvalue())
        self.assertNotIn("private response body", output.getvalue())

    def test_github_read_recovers_but_write_is_never_replayed(self):
        failure = SimpleNamespace(returncode=1, stdout=b"", stderr=b"HTTP 502 private response body")
        success = SimpleNamespace(returncode=0, stdout=b'{"ok":true}', stderr=b"")
        path = "repos/Synergie-ITCI/.github/rulesets/25061784"
        with patch("application_runner.subprocess.run", side_effect=[failure, success]) as run, patch("application_runner.time.sleep"):
            self.assertEqual(github_api(path), {"ok": True})
            self.assertEqual(run.call_count, 2)
        with patch("application_runner.subprocess.run", return_value=failure) as run:
            with self.assertRaisesRegex(RuntimeError, "GitHub release evidence unavailable"):
                github_api(path, method="POST", payload={"marker": "exact"})
            self.assertEqual(run.call_count, 1)

    def test_github_nontransient_read_is_not_retried(self):
        failure = SimpleNamespace(returncode=1, stdout=b"", stderr=b"HTTP 403 private response body")
        output = io.StringIO()
        with patch("application_runner.subprocess.run", return_value=failure) as run, patch("application_runner.time.sleep") as sleep, redirect_stderr(output):
            with self.assertRaisesRegex(RuntimeError, "GitHub release evidence unavailable"):
                github_api("repos/Synergie-ITCI/.github/rulesets/25061784")
            self.assertEqual(run.call_count, 1)
            sleep.assert_not_called()
        self.assertIn("HTTP 403", output.getvalue())
        self.assertNotIn("private response body", output.getvalue())

    def test_exact_log_redirect_uses_runner_token_only_on_github_api(self):
        path = "repos/Synergie-ITCI/programme-management-platform/actions/jobs/34/logs"
        redirect = urllib.error.HTTPError(
            "https://api.github.com/" + path, 302, "Found",
            {"Location": "https://signed.example.com/private-log"}, None,
        )
        response = Mock()
        response.status = 200
        response.read.return_value = b"exact detector log"
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.side_effect = [redirect, response]
        with patch.dict("application_runner.os.environ", {"GH_TOKEN": "runner-secret"}), patch(
            "application_runner.urllib.request.build_opener", return_value=opener
        ):
            self.assertEqual(github_api(path), b"exact detector log")
        first, second = [call.args[0] for call in opener.open.call_args_list]
        self.assertEqual(first.get_header("Authorization"), "Bearer runner-secret")
        self.assertIsNone(second.get_header("Authorization"))
        self.assertEqual(second.full_url, "https://signed.example.com/private-log")

    def test_exact_log_redirect_fails_closed_on_bad_location_or_http_403(self):
        path = "repos/Synergie-ITCI/programme-management-platform/actions/jobs/34/logs"
        for status, location in ((302, "http://signed.example.com/log"), (403, None)):
            with self.subTest(status=status):
                failure = urllib.error.HTTPError(
                    "https://api.github.com/" + path, status, "private",
                    {"Location": location} if location else {}, None,
                )
                opener = Mock()
                opener.open.side_effect = failure
                output = io.StringIO()
                with patch.dict("application_runner.os.environ", {"GH_TOKEN": "runner-secret"}), patch(
                    "application_runner.urllib.request.build_opener", return_value=opener
                ), redirect_stderr(output):
                    with self.assertRaisesRegex(RuntimeError, "evidence unavailable"):
                        github_api(path)
                self.assertEqual(opener.open.call_count, 1)
                self.assertNotIn("runner-secret", output.getvalue())
                self.assertNotIn("signed.example.com", output.getvalue())

    def test_exact_log_read_retries_transient_http_without_changing_endpoint(self):
        path = "repos/Synergie-ITCI/programme-management-platform/actions/jobs/34/logs"
        failure = urllib.error.HTTPError("https://api.github.com/" + path, 503, "Busy", {}, None)
        response = Mock()
        response.status = 200
        response.read.return_value = b"detector evidence"
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.side_effect = [failure, response]
        with patch.dict("application_runner.os.environ", {"GH_TOKEN": "runner-secret"}), patch(
            "application_runner.urllib.request.build_opener", return_value=opener
        ), patch("application_runner.time.sleep") as sleep:
            self.assertEqual(github_api(path), b"detector evidence")
        self.assertEqual(opener.open.call_count, 2)
        self.assertEqual(opener.open.call_args_list[0].args[0].full_url, opener.open.call_args_list[1].args[0].full_url)
        sleep.assert_called_once_with(1)

    def test_exact_log_read_rejects_oversized_binary_response(self):
        path = "repos/Synergie-ITCI/programme-management-platform/actions/jobs/34/logs"
        response = Mock()
        response.status = 200
        response.read.return_value = b"x" * (8 * 1024 * 1024 + 1)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch.dict("application_runner.os.environ", {"GH_TOKEN": "runner-secret"}), patch(
            "application_runner.urllib.request.build_opener", return_value=opener
        ):
            with self.assertRaisesRegex(RuntimeError, "evidence unavailable"):
                github_api(path)
        self.assertEqual(opener.open.call_count, 1)

    def setUp(self):
        self.calls = []
        self.failure = None
        self.closed = False
        outer = self

        class Receipt:
            def verify(self):
                outer.calls.append("verify")

            def consume(self):
                outer.calls.append("consume")
                if outer.failure == "consume":
                    raise ValueError("approval consumed elsewhere")

        class Engine:
            def __init__(self, manifest, *, aws, authorize, journal):
                outer.calls.append("constructed")

            def __getattr__(self, name):
                def operation(*args, **kwargs):
                    outer.calls.append(name)
                    if outer.failure == name:
                        raise RuntimeError("deterministic failure")
                    if name == "wait_runtime":
                        return {"api": {"digest": "sha256:" + "a" * 64}}
                    if name == "close":
                        outer.closed = True

                return operation

        self.receipt = Receipt()
        self.engine = Engine
        self.manifest = {
            "scope": "production-rehearsal",
            "application": {"source_sha": "b" * 40},
        }

    def execute(self):
        with tempfile.TemporaryDirectory() as folder:
            return execute_infrastructure(
                self.manifest,
                self.receipt,
                Path(folder) / "journal",
                aws=lambda *args: None,
                executor=self.engine,
            )

    def test_complete_infrastructure_sequence_cannot_claim_acceptance(self):
        report = self.execute()
        self.assertEqual(
            self.calls,
            [
                "constructed",
                "preflight",
                "consume",
                "prepare",
                "migrate",
                "start",
                "wait_runtime",
                "record",
                "close",
            ],
        )
        self.assertFalse(report["rehearsal_passed"])
        self.assertIn("APPLICATION_ACCEPTANCE_REQUIRED", report["status"])
        self.assertEqual(report["source_sha"], "b" * 40)
        self.assertTrue(self.closed)

    def test_production_and_staging_never_construct_an_executor(self):
        for scope in ("production", "staging", "production-rehearsal-other"):
            self.manifest["scope"] = scope
            with self.assertRaises(ValueError):
                self.execute()
        self.assertEqual(self.calls, [])

    def test_exact_pr780_update_attests_current_database_without_migration(self):
        from issued_windows import SQL_FREE_UPDATE_BASE, SQL_FREE_UPDATE_REVISIONS, SQL_FREE_UPDATE_SOURCE

        self.manifest.update(
            scope="production", operation="rollout", promotion_pr=780,
            base_sha=SQL_FREE_UPDATE_BASE,
            application={"source_sha": SQL_FREE_UPDATE_SOURCE},
            review_authorizations={"baseline": "59fbdeb7-566b-4d6a-bb40-429a7ffce165", "sql": None},
            database={"name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                      "before": SQL_FREE_UPDATE_REVISIONS, "after": SQL_FREE_UPDATE_REVISIONS},
            prior_tasks={"api": "old-api", "admin-web": "old-admin", "worker": "old-worker"},
            worker_digest="sha256:" + "f" * 64,
        )
        with tempfile.TemporaryDirectory() as folder:
            report = execute_production(
                self.manifest, self.receipt, Path(folder) / "journal",
                aws=lambda *args: None, executor=self.engine,
            )
        self.assertEqual(self.calls[:7], [
            "constructed", "preflight", "consume", "prepare",
            "attest_database", "attest_database", "record",
        ])
        self.assertNotIn("migrate", self.calls)
        self.assertIn("restore_worker", self.calls)
        self.assertFalse(report["production_live"])

    def test_exact_pr783_update_attests_current_database_without_migration(self):
        from issued_windows import SQL_FREE_PR783_BASE, SQL_FREE_PR783_SOURCE, SQL_FREE_UPDATE_REVISIONS

        self.manifest.update(
            scope="production", operation="rollout", promotion_pr=783,
            base_sha=SQL_FREE_PR783_BASE,
            application={"source_sha": SQL_FREE_PR783_SOURCE},
            review_authorizations={"baseline": "2d04d97f-b65e-494e-b53b-2f3cc1bba028", "sql": None},
            database={"name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                      "before": SQL_FREE_UPDATE_REVISIONS, "after": SQL_FREE_UPDATE_REVISIONS},
            prior_tasks={"api": "old-api", "admin-web": "old-admin", "worker": "old-worker"},
            worker_digest="sha256:" + "f" * 64,
        )
        with tempfile.TemporaryDirectory() as folder:
            report = execute_production(
                self.manifest, self.receipt, Path(folder) / "journal",
                aws=lambda *args: None, executor=self.engine,
            )
        self.assertEqual(self.calls[:7], [
            "constructed", "preflight", "consume", "prepare",
            "attest_database", "attest_database", "record",
        ])
        self.assertNotIn("migrate", self.calls)
        self.assertIn("restore_worker", self.calls)
        self.assertFalse(report["production_live"])

    def test_current_reviewed_sql_free_update_attests_without_migration(self):
        from issued_windows import CURRENT_PRODUCTION_REVISIONS

        self.manifest.update(
            scope="production", operation="rollout", promotion_pr=880,
            base_sha="a" * 40,
            application={"source_sha": "b" * 40},
            review_authorizations={
                "baseline": "11111111-1111-1111-1111-111111111111", "sql": None,
            },
            database={
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": CURRENT_PRODUCTION_REVISIONS,
                "after": CURRENT_PRODUCTION_REVISIONS,
            },
            prior_tasks={"api": "old-api", "admin-web": "old-admin", "worker": "old-worker"},
            worker_digest="sha256:" + "f" * 64,
        )
        with tempfile.TemporaryDirectory() as folder:
            execute_production(
                self.manifest, self.receipt, Path(folder) / "journal",
                aws=lambda *args: None, executor=self.engine,
            )
        self.assertEqual(self.calls[:7], [
            "constructed", "preflight", "consume", "prepare",
            "attest_database", "attest_database", "record",
        ])
        self.assertNotIn("migrate", self.calls)

    def test_pr923_attests_current_0083_without_running_migration(self):
        from issued_windows import PR923_BASE, PR923_REVISIONS, PR923_SOURCE

        self.manifest.update(
            scope="production", operation="rollout", promotion_pr=923,
            base_sha=PR923_BASE,
            application={"source_sha": PR923_SOURCE},
            review_authorizations={
                "baseline": "0d3d30a3-4204-455e-b366-16b5e1d30376", "sql": None,
            },
            database={
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": PR923_REVISIONS, "after": PR923_REVISIONS,
            },
            prior_tasks={"api": "old-api", "admin-web": "old-admin", "worker": "old-worker"},
            worker_digest="sha256:" + "f" * 64,
        )
        with tempfile.TemporaryDirectory() as folder:
            execute_production(
                self.manifest, self.receipt, Path(folder) / "journal",
                aws=lambda *args: None, executor=self.engine,
            )
        self.assertEqual(self.calls[:8], [
            "constructed", "preflight", "consume", "attest_queue_pre_stop",
            "prepare", "attest_database", "attest_database", "record",
        ])
        self.assertNotIn("migrate", self.calls)

    def test_pr929_attests_current_0083_without_running_migration(self):
        from issued_windows import PR929_BASE, PR929_REVISIONS, PR929_SOURCE

        self.manifest.update(
            scope="production", operation="rollout", promotion_pr=929,
            base_sha=PR929_BASE,
            application={"source_sha": PR929_SOURCE},
            review_authorizations={
                "baseline": "90862baa-fb43-4b6f-80a1-6cd7ee659f03", "sql": None,
            },
            database={
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": PR929_REVISIONS, "after": PR929_REVISIONS,
            },
            prior_tasks={"api": "old-api", "admin-web": "old-admin", "worker": "old-worker"},
            worker_digest="sha256:" + "f" * 64,
        )
        with tempfile.TemporaryDirectory() as folder:
            execute_production(
                self.manifest, self.receipt, Path(folder) / "journal",
                aws=lambda *args: None, executor=self.engine,
            )
        self.assertEqual(self.calls[:8], [
            "constructed", "preflight", "consume", "attest_queue_pre_stop",
            "prepare", "attest_database", "attest_database", "record",
        ])
        self.assertNotIn("migrate", self.calls)

    def test_pr938_migrates_0084_after_pre_stop_queue_proof(self):
        from issued_windows import PR938_BASE, PR938_SOURCE

        self.manifest.update(
            scope="production", operation="rollout", promotion_pr=938,
            base_sha=PR938_BASE,
            application={"source_sha": PR938_SOURCE},
            review_authorizations={
                "baseline": "4b3211f2-71e1-4532-808f-d91e24ce0dd5",
                "sql": "b3d37fc5-2a87-4b4a-a4c2-d4876c864e7b",
            },
            database={
                "name": "fieldzilla_production", "role": "pmp_fieldzilla_prod_migrator",
                "before": ["20260909_0041", "20261130_0083"],
                "after": ["20260909_0041", "20261201_0084"],
            },
            prior_tasks={"api": "old-api", "admin-web": "old-admin", "worker": "old-worker"},
            worker_digest="sha256:" + "f" * 64,
        )
        with tempfile.TemporaryDirectory() as folder:
            execute_production(
                self.manifest, self.receipt, Path(folder) / "journal",
                aws=lambda *args: None, executor=self.engine,
            )
        self.assertEqual(self.calls[:6], [
            "constructed", "preflight", "consume", "attest_queue_pre_stop", "prepare", "migrate",
        ])

    def test_production_is_separately_bound_and_does_not_claim_cutover(self):
        self.manifest.update(scope="production", operation="rollout", prior_tasks={"api": None, "admin-web": None, "worker": "exact"}, worker_digest="sha256:" + "f" * 64)
        with tempfile.TemporaryDirectory() as folder:
            report = execute_production(
                self.manifest, self.receipt, Path(folder) / "journal",
                aws=lambda *args: None, executor=self.engine,
            )
        self.assertEqual(
            self.calls,
            ["constructed", "preflight", "consume", "prepare", "migrate", "start", "wait_runtime", "restore_worker", "wait_worker", "record", "close"],
        )
        self.assertIs(report["production_live"], False)
        self.assertIn("CUTOVER_AND_ACCEPTANCE_REQUIRED", report["status"])

    def test_reviewed_pre_stop_queue_proof_precedes_service_preparation(self):
        for promotion_pr in (893, 915, 923, 929, 938):
            with self.subTest(promotion_pr=promotion_pr):
                self.calls.clear()
                self.manifest.update(
                    scope="production", operation="rollout", promotion_pr=promotion_pr,
                    prior_tasks={"api": "old-api", "admin-web": "old-admin", "worker": "old-worker"},
                    worker_digest="sha256:" + "f" * 64,
                )
                with tempfile.TemporaryDirectory() as folder:
                    execute_production(
                        self.manifest, self.receipt, Path(folder) / "journal",
                        aws=lambda *args: None, executor=self.engine,
                    )
                self.assertEqual(self.calls[:5], [
                    "constructed", "preflight", "consume", "attest_queue_pre_stop", "prepare",
                ])

    def test_production_missing_worker_binding_never_constructs_executor(self):
        self.manifest.update(scope="production", operation="rollout")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "prior worker"):
                execute_production(self.manifest, self.receipt, Path(folder) / "journal",
                                   aws=lambda *args: None, executor=self.engine)
        self.assertEqual(self.calls, [])

    def test_failure_does_not_retry_migration_or_silently_recover(self):
        for failure in ("preflight", "consume", "prepare", "migrate", "wait_runtime"):
            with self.subTest(failure=failure):
                self.calls.clear()
                self.closed = False
                self.failure = failure
                with self.assertRaises((RuntimeError, ValueError)):
                    self.execute()
                self.assertTrue(self.closed)
                self.assertEqual(self.calls.count(failure), 1)
                self.assertNotIn("record", self.calls)
                self.assertNotIn("hold_for_recovery", self.calls)
                if failure in {"preflight", "consume"}:
                    self.assertNotIn("prepare", self.calls)
                if failure == "migrate":
                    self.assertNotIn("start", self.calls)


class PolicyAuthorityTests(unittest.TestCase):
    def test_unproven_policy_blocks_receipt_before_any_aws_execution(self):
        manifest = {
            "operation": "rehearsal",
            "expires_at": "2026-11-10T18:00:00Z",
            "application": {},
            "scope": "production-rehearsal",
            "promotion_pr": 712,
            "caller_sha": "a" * 40,
        }
        args = SimpleNamespace(expires_at=manifest["expires_at"], approval_comment_id=1)
        receipt = Mock()
        checks = {"fixture": "current checks"}
        with (
            patch("application_runner.verify_rehearsal_context", return_value=checks),
            patch("application_runner.render"),
            patch("application_runner.ApprovalReceipt", return_value=receipt),
            patch(
                "application_runner.verify_qa_policy_evidence",
                side_effect=ValueError("policy proof rejected"),
            ) as policy,
            patch("application_runner.verify_issued_windows") as windows,
        ):
            with self.assertRaisesRegex(ValueError, "policy proof rejected"):
                validate(
                    b"{}",
                    manifest,
                    args,
                    api=Mock(),
                    environment={"GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1"},
                    central_sha="b" * 40,
                )
            self.assertEqual(policy.call_count, 1)
            windows.assert_not_called()
            receipt.verify.assert_not_called()
            receipt.consume.assert_not_called()


class WorkerTargetValidationTests(unittest.TestCase):
    API = "sha256:" + "a" * 64

    def manifest(self, **changes):
        base = {
            "operation": "rollout", "scope": "production", "expires_at": "2026-11-23T18:00:00Z",
            "application": {"api_digest": self.API},
            "prior_tasks": {"api": "a", "admin-web": "b", "worker": "c"},
            "worker_digest": "sha256:" + "f" * 64,
        }
        base.update(changes)
        return base

    def check(self, manifest):
        args = SimpleNamespace(expires_at="2026-11-23T18:00:00Z", approval_comment_id=1, execution_kind="production")
        # Contexts are patched out: only the manifest rules before them are under test.
        with (
            patch("application_runner.verify_production_context", side_effect=RuntimeError("context reached")),
        ):
            return validate(b"{}", manifest, args, api=Mock(), environment={}, central_sha="b" * 40)

    def test_a_target_that_is_not_the_api_digest_is_refused_before_any_context_check(self):
        for target in ("sha256:" + "9" * 64, "not-a-digest", 5):
            with self.subTest(target=target):
                with self.assertRaisesRegex(ValueError, "Worker target must be the approved API image digest"):
                    self.check(self.manifest(worker_target_digest=target))

    def test_the_api_digest_as_target_and_a_missing_target_both_proceed_to_context_checks(self):
        for manifest in (self.manifest(worker_target_digest=self.API), self.manifest()):
            with self.subTest(manifest=sorted(manifest)):
                with self.assertRaisesRegex(RuntimeError, "context reached"):
                    self.check(manifest)


class WorkflowTests(unittest.TestCase):
    def test_reusable_only_main_identity_before_credentials_and_no_application_checkout(
        self,
    ):
        source = (
            ROOT / ".github/workflows/fieldzilla-production-application.yml"
        ).read_text()
        workflow = parse_workflow_yaml(source)
        # The central loader supports optional PyYAML (YAML 1.1, where `on`
        # is True) and its dependency-free fallback. GitHub accepts this key.
        triggers = workflow.get("on", workflow.get(True))
        self.assertEqual(set(triggers), {"workflow_call"})
        self.assertEqual(
            workflow["concurrency"],
            {
                "group": "fieldzilla-production-hosting",
                "cancel-in-progress": False,
            },
        )
        jobs = workflow["jobs"]
        self.assertEqual(set(jobs), {"isolated-infrastructure"})
        job = jobs["isolated-infrastructure"]
        self.assertEqual(job["environment"], "synergie-app-production")
        steps = job["steps"]
        identity = steps[0]["run"]
        for value in (
            "refs/heads/main",
            "workflow_dispatch",
            "job_workflow_ref",
            "job_workflow_sha",
        ):
            self.assertIn(value, identity)
        self.assertIn("release_ref.get('type') != 'tag'", identity)
        self.assertIn("target.get('sha') != os.environ['CENTRAL_SHA']", identity)
        self.assertIn("'job_workflow_sha': tag_object_sha", identity)
        self.assertIn("mismatched = [key for key, value in required.items()", identity)
        self.assertNotIn("'job_workflow_sha': os.environ['CENTRAL_SHA']", identity)
        verify = next(
            i for i, step in enumerate(steps) if "unused owner" in step.get("name", "")
        )
        credentials = next(
            i
            for i, step in enumerate(steps)
            if step.get("uses", "").startswith("aws-actions/")
        )
        self.assertLess(verify, credentials)
        role = steps[credentials]["with"]["role-to-assume"]
        self.assertIn("SynergieFieldzillaProductionRehearsalApplicationDeploy", role)
        self.assertIn("SynergieFieldzillaProductionApplicationDeploy", role)
        self.assertIn("inputs.execution-kind == 'production'", role)
        checkouts = [
            step
            for step in steps
            if step.get("uses", "").startswith("actions/checkout@")
        ]
        self.assertEqual(len(checkouts), 1)
        self.assertEqual(checkouts[0]["with"]["repository"], "Synergie-ITCI/.github")
        self.assertIs(checkouts[0]["with"]["persist-credentials"], False)
        self.assertNotIn("secrets: inherit", source)

    def test_read_only_recovery_assessment_precedes_artifact_upload(self):
        source = (ROOT / ".github/workflows/fieldzilla-production-application.yml").read_text()
        steps = parse_workflow_yaml(source)["jobs"]["isolated-infrastructure"]["steps"]
        execution = next(i for i, step in enumerate(steps) if "consume authorization" in step.get("name", ""))
        assessment = next(i for i, step in enumerate(steps) if "Assess any interrupted" in step.get("name", ""))
        upload = next(i for i, step in enumerate(steps) if "Preserve metadata-only" in step.get("name", ""))
        self.assertLess(execution, assessment)
        self.assertLess(assessment, upload)
        self.assertEqual(steps[assessment]["if"], "always()")
        self.assertIn("application_recovery.py", steps[assessment]["run"])
        self.assertIn("fieldzilla-recovery-assessment.json", steps[upload]["with"]["path"])


class ContextBindingTests(unittest.TestCase):
    def test_ref_drift_prevents_verification_and_consumption(self):
        calls = []

        class Receipt:
            def verify(self):
                calls.append("receipt verified")

            def consume(self):
                calls.append("receipt consumed")

        changed = False

        def context():
            calls.append("context verified")
            if changed:
                raise ValueError("source or current checks changed")

        bound = ContextBoundReceipt(Receipt(), context)
        bound.verify()
        bound.consume()
        self.assertEqual(
            calls,
            [
                "context verified",
                "receipt verified",
                "context verified",
                "receipt consumed",
            ],
        )
        changed = True
        calls.clear()
        for operation in (bound.verify, bound.consume):
            with self.assertRaises(ValueError):
                operation()
        self.assertEqual(calls, ["context verified", "context verified"])


if __name__ == "__main__":
    unittest.main()
