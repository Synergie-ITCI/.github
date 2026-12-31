from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "pr-qa" / "pr_qa.py"
NODE_RESOLVER = ROOT / "pr-qa" / "resolve_node_version.py"
PHP_RESOLVER = ROOT / "pr-qa" / "resolve_php_version.py"


def load_engine_module():
    spec = importlib.util.spec_from_file_location("pr_qa_engine", ENGINE)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.path.insert(0, str(ENGINE.parent))
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class PrQaRegressionTests(unittest.TestCase):
    def test_exact_critical_infrastructure_authorization_is_bound_to_pr_and_bytes(self):
        engine = load_engine_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            path = "deploy/ssm-fis-gate-d-production.sh"
            (repo / "deploy").mkdir()
            (repo / path).write_text("reviewed\n")
            digest = hashlib.sha256((repo / path).read_bytes()).hexdigest()
            item = {
                "repository": "Synergie-ITCI/fis.synergielms.com", "pr_number": 36,
                "expected_head_sha": "a" * 40, "expected_base_sha": "b" * 40,
                "paths": [path], "file_sha256": {path: digest},
            }
            event = {"repository": {"full_name": item["repository"]},
                     "pull_request": {"number": 36, "head": {"sha": "a" * 40},
                                      "base": {"sha": "b" * 40}}}
            ctx = engine.PRContext(repo=repo, config={},
                                   policy={"governance": {"critical_infrastructure_paths": [item]}},
                                   changed_files=[path], event=event)
            with mock.patch.object(engine, "run_git", return_value="a" * 40):
                self.assertIs(engine.governed_critical_infrastructure_authorization(ctx, path), item)
                (repo / path).write_text("modified\n")
                self.assertIsNone(engine.governed_critical_infrastructure_authorization(ctx, path))

    def test_protected_staging_critical_authorization_requires_ancestry_tip_and_bytes(self):
        engine = load_engine_module()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            path = "deploy/ssm-fis-gate-d-production.sh"
            (repo / "deploy").mkdir()
            (repo / path).write_text("reviewed\n")
            digest = hashlib.sha256((repo / path).read_bytes()).hexdigest()
            item = {
                "repository": "Synergie-ITCI/fis.synergielms.com", "pr_number": 30,
                "protected_staging_ancestor_sha": "a" * 40, "expected_base_sha": "b" * 40,
                "paths": [path], "file_sha256": {path: digest},
            }
            event = {"repository": {"full_name": item["repository"]},
                     "pull_request": {"number": 30, "head": {"sha": "c" * 40, "ref": "staging"},
                                      "base": {"sha": "b" * 40, "ref": "main"}}}
            ctx = engine.PRContext(repo=repo, config={},
                                   policy={"governance": {"critical_infrastructure_paths": [item]}},
                                   changed_files=[path], event=event,
                                   head_ref="staging", base_ref="main")
            with (mock.patch.object(engine, "run_git", return_value="c" * 40),
                  mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value="c" * 40),
                  mock.patch.object(engine, "commit_is_ancestor", return_value=True)):
                self.assertIs(engine.governed_critical_infrastructure_authorization(ctx, path), item)
                (repo / path).write_text("modified\n")
                self.assertIsNone(engine.governed_critical_infrastructure_authorization(ctx, path))
                (repo / path).write_text("reviewed\n")
                with mock.patch.object(engine, "commit_is_ancestor", return_value=False):
                    self.assertIsNone(engine.governed_critical_infrastructure_authorization(ctx, path))
                with mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value="d" * 40):
                    self.assertIsNone(engine.governed_critical_infrastructure_authorization(ctx, path))
                ctx.head_ref = "feature"
                self.assertIsNone(engine.governed_critical_infrastructure_authorization(ctx, path))
                ctx.head_ref = "staging"
                event["pull_request"]["number"] = 31
                self.assertIsNone(engine.governed_critical_infrastructure_authorization(ctx, path))

    def test_secret_markdown_count_reconciles_with_complete_json(self):
        engine = load_engine_module()
        inherited = json.loads((ROOT / "policy/pr-qa-policy.json").read_text())[
            "release_preflight_dispositions"]["inherited_synthetic_fixtures"]["synthetic_fixture_findings"]
        details = [f"{item['path']}: {item['label']}. line_sha256={item['line_sha256']}"
                   for item in inherited]
        result = engine.CheckResult("Secrets", "FAIL", "High-confidence secret indicators found.", details)
        summary = {
            "detected_technologies": [], "repository": "Synergie-ITCI/.github",
            "policy_id": "synergie-pr-qa-enterprise-v1", "base_ref": "main", "head_ref": "feature/test",
            "changed_files": 1, "additions": 1, "deletions": 0, "gate_statuses": {"Secrets": "FAIL"},
            "risk_score": 0, "overall_result": "FAIL", "merge_readiness": "NOT READY",
        }
        markdown = engine.render_markdown_report(summary, [result])
        machine = engine.render_json_report(summary, [result], SimpleNamespace(command_log=[]))
        self.assertEqual(len(details), 26)
        self.assertEqual(len(machine["results"][0]["details"]), 26)
        self.assertIn("26 findings; 6 shown; 20 omitted; complete set in JSON", markdown)
        self.assertEqual(markdown.count("sha256"), 6)
        self.assertEqual(machine["results"][0]["status"], "FAIL")

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="prqa-regression-"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        fake_gitleaks = self.bin / "gitleaks"
        fake_gitleaks.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        fake_gitleaks.chmod(0o755)
        self.env = dict(os.environ)
        for key in ["GITHUB_REPOSITORY", "GITHUB_WORKSPACE", "GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR"]:
            self.env.pop(key, None)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env.get("PATH", "")
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def init_repo(self, name: str, *, profile: str = "application") -> tuple[Path, str]:
        repo = self.tmp / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "qa@example.invalid")
        self.git(repo, "config", "user.name", "QA Regression")
        self.write(repo / ".github" / "pr-qa.yml", self.base_config(profile=profile))
        self.write(repo / ".github" / "CODEOWNERS", "* @synergie/security\n.github/** @synergie/devops\n")
        self.write(repo / "README.md", "# regression\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: baseline")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "feature/regression")
        return repo, base

    def init_repo_with_migration_protection(self, name: str) -> tuple[Path, str]:
        repo = self.tmp / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "qa@example.invalid")
        self.git(repo, "config", "user.name", "QA Regression")
        self.write(
            repo / ".github" / "pr-qa.yml",
            """version: 1
repository:
  profile: application
  criticality: medium
  protected_paths:
    - .github/**
    - apps/api/alembic/**
gates:
  repository_hygiene: true
  formatting: true
  lint: true
  build: true
  tests: true
  git_validation: true
  secrets: true
  dependencies: true
  licence: true
  deployment_safety: true
  persistent_data_safety: true
  database_safety: true
  documentation: true
  protected_resources: true
  advisory_review: true
  risk: true
  evidence: true
""",
        )
        self.write(repo / ".github" / "CODEOWNERS", ".github/** @SaurabhVermaIN\n")
        self.write(repo / "README.md", "# regression\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: baseline")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "feature/regression")
        return repo, base

    def run_engine(self, repo: Path, base: str, *, static_only: bool = False) -> tuple[int, str]:
        code, report, _, _ = self.run_engine_with_artifacts(repo, base, static_only=static_only)
        return code, report

    def central_action_contract_repo(
        self,
        workflow_with: str,
        *,
        tag: str = "pr-qa-v1-rc146",
        tagged_action_yml: str | None = None,
        worktree_action_yml: str | None = None,
        action_name: str = "opentofu-plan-authorizer",
        create_tag: bool = True,
    ) -> Path:
        """Build a real git repository with the action's manifest committed and TAGGED at
        an exact ref -- this is what the resolver must read via `git show <tag>:path`, not
        whatever the working tree happens to contain. `worktree_action_yml`, when given,
        writes DIFFERENT (uncommitted) content on top after tagging, to prove the resolver
        never substitutes that PR-head content for the pinned historical one."""
        repo = self.tmp / f"central-action-contract-{uuid4().hex}"
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "qa@example.invalid")
        self.git(repo, "config", "user.name", "QA Regression")
        default_action_yml = """name: Contract Fixture
inputs:
  command:
    required: true
  artifact-dir:
    required: false
  defaulted-mode:
    required: true
    default: normal
runs:
  using: composite
  steps:
    - shell: bash
      run: echo ok
"""
        self.write(
            repo / "actions" / action_name / "action.yml",
            tagged_action_yml if tagged_action_yml is not None else default_action_yml,
        )
        self.write(
            repo / ".github" / "workflows" / "fieldzilla.yml",
            f"""name: Contract Fixture
on: workflow_dispatch
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - name: Verify artifact
        uses: Synergie-ITCI/.github/actions/{action_name}@{tag}
        with:
{workflow_with}
""",
        )
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: contract fixture baseline")
        if create_tag:
            self.git(repo, "tag", tag)
        if worktree_action_yml is not None:
            self.write(repo / "actions" / action_name / "action.yml", worktree_action_yml)
        return repo

    def test_central_action_contract_rejects_rc143_rc146_input_mismatch(self) -> None:
        engine = load_engine_module()
        repo = self.central_action_contract_repo(
            "          command: verify-artifact-files\n"
            "          artifact-directory: ${{ runner.temp }}/approved\n"
        )

        violations = engine.validate_central_action_inputs(repo)

        self.assertTrue(any("undeclared input `artifact-directory`" in item for item in violations), violations)

    def test_central_action_contract_accepts_valid_matching_inputs(self) -> None:
        engine = load_engine_module()
        repo = self.central_action_contract_repo(
            "          command: verify-artifact-files\n"
            "          artifact-dir: ${{ runner.temp }}/approved\n"
        )

        self.assertEqual(engine.validate_central_action_inputs(repo), [])

    def test_central_action_contract_rejects_unknown_input(self) -> None:
        engine = load_engine_module()
        repo = self.central_action_contract_repo(
            "          command: verify-artifact-files\n"
            "          artifact-dir: ${{ runner.temp }}/approved\n"
            "          surprise: nope\n"
        )

        violations = engine.validate_central_action_inputs(repo)

        self.assertTrue(any("undeclared input `surprise`" in item for item in violations), violations)

    def test_central_action_contract_rejects_missing_required_input(self) -> None:
        engine = load_engine_module()
        repo = self.central_action_contract_repo("          artifact-dir: ${{ runner.temp }}/approved\n")

        violations = engine.validate_central_action_inputs(repo)

        self.assertTrue(any("missing required input `command`" in item for item in violations), violations)

    def test_central_action_contract_accepts_optional_and_defaulted_inputs(self) -> None:
        engine = load_engine_module()
        repo = self.central_action_contract_repo("          command: verify-inputs\n")

        self.assertEqual(engine.validate_central_action_inputs(repo), [])

    def test_central_action_contract_never_substitutes_worktree_for_pinned_tag(self) -> None:
        """This is the exact regression this fix addresses: a PR that adds a new input to
        the LOCAL working-tree action.yml (not yet released under any tag) must not cause
        the resolver to validate against that local content -- it must resolve the actual
        immutable tag's content, which does not have the new input, and reject a step that
        supplies it. Conversely, a genuinely historical input the pinned tag DOES declare
        (but a broken local edit might accidentally omit) must still be accepted, because
        the pinned tag -- not the working tree -- is authoritative."""
        engine = load_engine_module()
        tagged = """name: Contract Fixture
inputs:
  command:
    required: true
  authorization-id:
    required: false
runs:
  using: composite
  steps:
    - shell: bash
      run: echo ok
"""
        # Working tree (PR head) adds a brand-new input not in any released tag, and
        # (accidentally or not) drops authorization-id entirely.
        worktree = """name: Contract Fixture
inputs:
  command:
    required: true
  image-digest-map:
    required: false
runs:
  using: composite
  steps:
    - shell: bash
      run: echo ok
"""
        repo = self.central_action_contract_repo(
            "          command: verify-inputs\n"
            "          authorization-id: fieldzilla-1\n",
            tagged_action_yml=tagged,
            worktree_action_yml=worktree,
        )

        violations = engine.validate_central_action_inputs(repo)

        # authorization-id IS declared at the pinned tag -- must be accepted even though
        # the working tree no longer has it.
        self.assertFalse(violations, violations)

        # A step supplying the working-tree-only new input, against the same old pin,
        # must be rejected -- the pinned tag genuinely does not know it yet.
        repo2 = self.central_action_contract_repo(
            "          command: verify-inputs\n"
            "          image-digest-map: '{}'\n",
            tagged_action_yml=tagged,
            worktree_action_yml=worktree,
        )
        violations2 = engine.validate_central_action_inputs(repo2)
        self.assertTrue(any("undeclared input `image-digest-map`" in item for item in violations2), violations2)

    def test_central_action_contract_fails_closed_on_unresolvable_tag(self) -> None:
        engine = load_engine_module()
        repo = self.central_action_contract_repo(
            "          command: verify-inputs\n",
            tag="pr-qa-v1-rc999999-never-released",
            create_tag=False,
        )

        violations = engine.validate_central_action_inputs(repo)

        self.assertTrue(any("could not resolve the exact pinned action contract" in item for item in violations), violations)

    def test_central_action_contract_fails_closed_on_unresolvable_action_path(self) -> None:
        engine = load_engine_module()
        # A real, tagged repo exists, but the workflow references an action path that was
        # never committed under that tag at all.
        repo = self.central_action_contract_repo("          command: verify-inputs\n")
        self.write(
            repo / ".github" / "workflows" / "fieldzilla.yml",
            """name: Contract Fixture
on: workflow_dispatch
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - name: Verify artifact
        uses: Synergie-ITCI/.github/actions/this-action-does-not-exist@pr-qa-v1-rc146
        with:
          command: verify-inputs
""",
        )

        violations = engine.validate_central_action_inputs(repo)

        self.assertTrue(any("could not resolve the exact pinned action contract" in item for item in violations), violations)

    def test_central_action_contract_handles_both_apply_and_bootstrap_shaped_workflows(self) -> None:
        """Two different workflow files, same action, same tag -- both must be validated
        independently and correctly against the one pinned contract (this is the exact
        real-world shape: fieldzilla-staging-opentofu-apply.yml and
        fieldzilla-staging-opentofu-bootstrap.yml both pin opentofu-plan-authorizer)."""
        engine = load_engine_module()
        tagged = """name: Contract Fixture
inputs:
  command:
    required: true
  authorization-id:
    required: false
  ecs-families:
    required: false
runs:
  using: composite
  steps:
    - shell: bash
      run: echo ok
"""
        repo = self.central_action_contract_repo(
            "          command: verify-inputs\n"
            "          authorization-id: fieldzilla-1\n",
            tagged_action_yml=tagged,
        )
        self.write(
            repo / ".github" / "workflows" / "bootstrap.yml",
            """name: Bootstrap Fixture
on: workflow_dispatch
jobs:
  bootstrap:
    runs-on: ubuntu-latest
    steps:
      - name: Validate bootstrap authorization inputs
        uses: Synergie-ITCI/.github/actions/opentofu-plan-authorizer@pr-qa-v1-rc146
        with:
          command: verify-inputs
          ecs-families: fieldzilla-staging-api
""",
        )

        violations = engine.validate_central_action_inputs(repo)

        self.assertEqual(violations, [])

    def test_central_action_contract_rejects_genuinely_undeclared_input_at_pinned_tag(self) -> None:
        engine = load_engine_module()
        tagged = """name: Contract Fixture
inputs:
  command:
    required: true
runs:
  using: composite
  steps:
    - shell: bash
      run: echo ok
"""
        repo = self.central_action_contract_repo(
            "          command: verify-inputs\n"
            "          this-was-never-declared: nope\n",
            tagged_action_yml=tagged,
        )

        violations = engine.validate_central_action_inputs(repo)

        self.assertTrue(any("undeclared input `this-was-never-declared`" in item for item in violations), violations)

    def run_engine_with_artifacts(
        self,
        repo: Path,
        base: str,
        *,
        static_only: bool = False,
        base_ref: str = "main",
        head_ref: str = "feature/regression",
        head_sha: str = "HEAD",
        actor: str = "",
        pr_author: str = "SaurabhVermaIN",
        override_reason: str = "",
        review_policy: dict | None = None,
        policy_path: Path | None = None,
        repository: str = "",
        baseline_alignment: bool = False,
        body_extra: str = "",
        event_labels: list[str] | None = None,
        body_override: str | None = None,
        pr_number: int = 123,
        extra_args: list[str] | None = None,
    ) -> tuple[int, str, dict, Path]:
        event = repo / "event.json"
        labels = [{"name": label} for label in (event_labels or [])]
        body = (
            "## Business Purpose\nRegression test.\n"
            "## Testing Performed\nLocal automated regression.\n"
            "## Rollback Strategy\nRevert this PR.\n"
            "## Linked Issue\nhttps://github.com/Synergie-ITCI/.github/issues/123\n"
            "## Screenshots\nN/A\n"
            "## PR Consolidation\nADDITIONAL_PR_REQUIRED: NO\n\nREMAINING_PR_COUNT: 0\n"
            f"{body_extra}"
        )
        event.write_text(
            json.dumps(
                {
                    "pull_request": {
                        "number": pr_number,
                        "user": {"login": pr_author},
                        "base": {"sha": base, "ref": base_ref},
                        "head": {"sha": head_sha, "ref": head_ref},
                        "labels": labels,
                        "body": body_override if body_override is not None else body,
                    }
                }
            ),
            encoding="utf-8",
        )
        report = repo / "report.md"
        json_report = repo / "report.json"
        audit = repo / "emergency-override-audit.json"
        review_policy_input = repo / "review-policy-input.json"
        args = [
            "python3",
            str(ENGINE),
            "--repo",
            str(repo),
            "--event-path",
            str(event),
            "--out",
            str(report),
            "--json-out",
            str(json_report),
        ]
        if policy_path is not None:
            args.extend(["--policy", str(policy_path)])
        if static_only:
            args.append("--static-only")
        if review_policy is not None:
            review_policy_input.write_text(json.dumps(review_policy), encoding="utf-8")
            args.extend(["--review-policy-input", str(review_policy_input)])
        if extra_args:
            args.extend(extra_args)
        env = dict(self.env)
        env["GITHUB_WORKSPACE"] = str(repo)
        if repository:
            env["GITHUB_REPOSITORY"] = repository
        if baseline_alignment:
            env["PR_QA_BASELINE_ALIGNMENT"] = "true"
        if actor:
            env["GITHUB_ACTOR"] = actor
        if override_reason:
            args.extend(["--emergency-override-reason", override_reason, "--emergency-override-out", str(audit)])
        # Historical baseline tests keep their gate assertions; provide the newly
        # mandatory bounded schema and mocked live HTTP evidence in the test runner.
        if policy_path is not None:
            policy_data = json.loads(policy_path.read_text())
            baseline = policy_data.get("one_time_baseline_alignment", {})
            if baseline and "one_time_branch_alignment" not in policy_data:
                from datetime import datetime, timedelta, timezone
                now = datetime.now(timezone.utc)
                baseline.update(pr_number=pr_number, authorization_id="00000000-0000-4000-8000-000000000001",
                                purpose="Historical baseline regression fixture", issued_at=now.isoformat(),
                                allowed_effective_additions=1000000, allowed_changed_files=10000)
                if baseline.get("expires_after") == "2099-12-31T23:59:59Z":
                    baseline["expires_after"] = (now + timedelta(hours=1)).isoformat()
                if baseline.get("source_overlay"):
                    baseline["expected_head_sha"] = self.git(repo, "rev-parse", "HEAD").stdout.strip()
                modern_policy = self.tmp / "live-baseline-test-policy.json"
                modern_policy.write_text(json.dumps(policy_data))
                args[args.index("--policy") + 1] = str(modern_policy)
                resolved_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip() if head_sha == "HEAD" else head_sha
                live = {"number": pr_number, "state": "open", "merged": False, "draft": False,
                        "body": body_override if body_override is not None else body,
                        "head": {"ref": head_ref, "sha": resolved_sha, "repo": {"id": 1234, "full_name": repository}},
                        "base": {"ref": base_ref, "sha": base, "repo": {"id": 1234, "full_name": repository}}}
                runner = self.tmp / "live-baseline-test-runner.py"
                runner.write_text(
                    "import runpy, sys\nfrom unittest import mock\n"
                    + f"sys.path.insert(0, {str(ENGINE.parent)!r})\n"
                    + "import baseline_authorization\n"
                    + f"with mock.patch.object(baseline_authorization, 'read_live_pr', return_value={live!r}):\n"
                    + f"    sys.argv = {[str(ENGINE), *args[2:]]!r}\n"
                    + f"    runpy.run_path({str(ENGINE)!r}, run_name='__main__')\n"
                )
                args = ["python3", str(runner)]
                env.update(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="pull_request",
                           GITHUB_REPOSITORY_ID="1234", GITHUB_REF=f"refs/pull/{pr_number}/merge", GH_TOKEN="fixture")
        completed = subprocess.run(args, text=True, capture_output=True, env=env, check=False)
        report_text = report.read_text(encoding="utf-8") if report.exists() else completed.stdout
        parsed_json = json.loads(json_report.read_text(encoding="utf-8")) if json_report.exists() else {}
        return completed.returncode, report_text, parsed_json, audit

    def test_staging_base_reports_developer_handoff_ready_from_overall_result(self) -> None:
        repo, base = self.init_repo("staging-handoff-ready")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="staging",
            head_ref="development",
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["overall_result"], "PASS")
        self.assertEqual(report_json["summary"]["developer_handoff_ready"], "YES")
        self.assertIn("DEVELOPER_HANDOFF_READY: YES", report)

    def test_staging_base_reports_developer_handoff_not_ready_when_qa_fails(self) -> None:
        repo, base = self.init_repo("staging-handoff-blocked")
        self.write(repo / ".env", "APP_TOKEN=placeholder\n")
        self.git(repo, "add", ".env")
        self.git(repo, "commit", "-q", "-m", "test: add unsafe env file")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="staging",
            head_ref="development",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["overall_result"], "FAIL")
        self.assertEqual(report_json["summary"]["developer_handoff_ready"], "NO")
        self.assertIn("DEVELOPER_HANDOFF_READY: NO", report)

    def test_technical_pass_persists_and_reuses_after_evidence_only_fix(self) -> None:
        repo, base = self.init_repo("technical-baseline-reuse")
        self.write(repo / "app.py", "def answer():\n    return 42\n")
        self.write(repo / "tests" / "test_app.py", "from app import answer\n\n\ndef test_answer():\n    assert answer() == 42\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "feat: add app code")

        baseline = repo / ".pr-qa-technical-baseline" / "technical-baseline.json"
        packet = repo / "qa-packet.json"
        bad_body = (
            "## Business Purpose\nRegression test.\n"
            "## Testing Performed\nLocal automated regression.\n"
            "## Rollback Strategy\nRevert this PR.\n"
            "## Linked Issue\nTBD\n"
        )
        code, _, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            body_override=bad_body,
            extra_args=[
                "--no-command-runs",
                "--technical-baseline-out",
                str(baseline),
                "--qa-packet-out",
                str(packet),
            ],
        )
        self.assertEqual(code, 0)
        self.assertTrue(baseline.exists())
        persisted = json.loads(baseline.read_text(encoding="utf-8"))
        self.assertEqual(persisted["status"], "PASS")
        self.assertEqual(report_json["summary"]["technical_baseline"]["status"], "CREATED")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Evidence"], "WARNING")

        packet_reuse = repo / "qa-packet-reuse.json"
        code, _, reused_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=[
                "--no-command-runs",
                "--technical-baseline-in",
                str(baseline),
                "--qa-packet-out",
                str(packet_reuse),
            ],
        )
        self.assertEqual(code, 0)
        self.assertEqual(reused_json["summary"]["technical_baseline"]["status"], "REUSED")
        commands = "\n".join(item["command"] for item in reused_json["commands"])
        self.assertNotIn("compileall", commands)
        self.assertNotIn("pytest", commands)
        self.assertNotIn("pip_audit", commands)
        self.assertTrue(packet_reuse.exists())
        qa_packet = json.loads(packet_reuse.read_text(encoding="utf-8"))
        self.assertTrue(qa_packet["technical_validation"]["reused"])
        self.assertEqual(qa_packet["current_evidence"]["gate_statuses"]["Evidence"], "PASS")

    def test_technical_setup_verifier_reuses_only_valid_current_binding(self) -> None:
        repo, base = self.init_repo("technical-setup-verifier")
        self.write(repo / "app.py", "def answer():\n    return 42\n")
        self.git(repo, "add", "app.py")
        self.git(repo, "commit", "-q", "-m", "feat: add app code")
        baseline = repo / "technical-baseline.json"
        code, _, _, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs", "--technical-baseline-out", str(baseline)],
        )
        self.assertEqual(code, 0)

        def verify(path: Path) -> str:
            output = repo / "verify-output.txt"
            output.unlink(missing_ok=True)
            result = subprocess.run(
                [
                    "python3", str(ENGINE), "--repo", str(repo),
                    "--event-path", str(repo / "event.json"),
                    "--technical-baseline-in", str(path),
                    "--technical-baseline-verify-out", str(output),
                ],
                cwd=repo, env=self.env, text=True, capture_output=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return output.read_text(encoding="utf-8").strip()

        self.assertEqual(verify(baseline), "reusable=true")
        stale = json.loads(baseline.read_text(encoding="utf-8"))
        stale["status"] = "FAIL"
        baseline.write_text(json.dumps(stale), encoding="utf-8")
        self.assertEqual(verify(baseline), "reusable=false")
        self.assertEqual(verify(repo / "missing-baseline.json"), "reusable=false")

    def test_technical_baseline_invalidates_on_content_or_policy_change(self) -> None:
        repo, base = self.init_repo("technical-baseline-invalidates")
        self.write(repo / "app.py", "def answer():\n    return 42\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "feat: add app code")
        baseline = repo / ".pr-qa-technical-baseline" / "technical-baseline.json"
        code, _, _, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs", "--technical-baseline-out", str(baseline)],
        )
        self.assertEqual(code, 0)
        original_head = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.write(repo / "app.py", "def answer():\n    return 43\n")
        self.git(repo, "add", "app.py")
        self.git(repo, "commit", "-q", "-m", "fix: change app code")
        code, _, content_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs", "--technical-baseline-in", str(baseline)],
        )
        self.assertEqual(code, 0)
        self.assertEqual(content_json["summary"]["technical_baseline"]["status"], "NONE")
        self.assertTrue(content_json["summary"]["technical_baseline"]["reuse_details"])

        policy = json.loads((ROOT / "policy" / "pr-qa-policy.json").read_text(encoding="utf-8"))
        policy["policy_id"] = "changed-policy-for-regression"
        policy_path = repo / "policy.json"
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        self.git(repo, "checkout", "-q", "-B", "feature/regression", original_head)
        code, _, policy_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            policy_path=policy_path,
            extra_args=["--no-command-runs", "--technical-baseline-in", str(baseline)],
        )
        self.assertEqual(code, 0)
        self.assertEqual(policy_json["summary"]["technical_baseline"]["status"], "NONE")
        self.assertTrue(policy_json["summary"]["technical_baseline"]["reuse_details"])

    def test_technical_fail_and_cross_repo_baselines_are_rejected(self) -> None:
        repo, base = self.init_repo("technical-baseline-rejects")
        self.write(repo / "app.py", "def answer():\n    return 42\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "feat: add app code")
        baseline = repo / ".pr-qa-technical-baseline" / "technical-baseline.json"
        code, _, _, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs", "--technical-baseline-out", str(baseline)],
        )
        self.assertEqual(code, 0)

        failed_baseline = json.loads(baseline.read_text(encoding="utf-8"))
        failed_baseline["status"] = "FAIL"
        failed_path = repo / "failed-baseline.json"
        failed_path.write_text(json.dumps(failed_baseline), encoding="utf-8")
        code, _, failed_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs", "--technical-baseline-in", str(failed_path)],
        )
        self.assertEqual(code, 0)
        self.assertEqual(failed_json["summary"]["technical_baseline"]["status"], "NONE")
        self.assertIn("PASS status", "\n".join(failed_json["summary"]["technical_baseline"]["reuse_details"]))

        cross_repo = json.loads(baseline.read_text(encoding="utf-8"))
        cross_repo["binding"]["repository"] = "Synergie-ITCI/other"
        cross_repo_path = repo / "cross-repo-baseline.json"
        cross_repo_path.write_text(json.dumps(cross_repo), encoding="utf-8")
        code, _, cross_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs", "--technical-baseline-in", str(cross_repo_path)],
        )
        self.assertEqual(code, 0)
        self.assertEqual(cross_json["summary"]["technical_baseline"]["status"], "NONE")
        self.assertIn("repository", "\n".join(cross_json["summary"]["technical_baseline"]["reuse_details"]))

    def baseline_policy_for(
        self,
        *,
        base_sha: str,
        head_sha: str,
        enabled: bool = True,
        expires_after: str = "2099-12-31T23:59:59Z",
        minimum_changed_files: int = 1,
        gitleaks_allowlist: list[dict] | None = None,
    ) -> Path:
        policy = json.loads((ROOT / "policy" / "pr-qa-policy.json").read_text(encoding="utf-8"))
        policy["one_time_baseline_alignment"] = {
            "enabled": enabled,
            "repository": "Synergie-ITCI/telemedicine-backend",
            "base_ref": "main",
            "head_ref": "release/production-baseline-alignment-20260812",
            "expected_base_sha": base_sha,
            "expected_head_sha": head_sha,
            "expires_after": expires_after,
            "minimum_changed_files": minimum_changed_files,
            "required_pr_body_marker": "ONE-TIME TELEMEDICINE PRODUCTION BASELINE AUTHORIZATION",
            "relaxations": [
                "diff_size",
                "changed_file_count",
                "historical_commit_volume",
                "historical_migration_count",
                "generated_static_baseline_content",
                "baseline_binary_assets",
                "exact_approved_tree_secret_scan",
                "environment_fixture_classification",
                "exact_gitleaks_fingerprint_allowlist",
                "exact_secret_fallback_allowlist",
            ],
            "environment_files": {
                "safe_paths": [".env.testing"],
                "required_markers_by_path": {
                    ".env.testing": [
                        "APP_ENV=testing",
                        "APP_KEY=base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                    ]
                },
                "forbidden_patterns": [
                    "AKIA[0-9A-Z]{16}",
                    "gh[pousr]_[A-Za-z0-9_]{30,}",
                    "(?im)^(DB_PASSWORD|JWT_SECRET)\\s*=\\s*['\\\" ]*(?!$|null$|<required_|\\$\\{|base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=)[^#\\s>]+",
                ],
            },
            "binary_assets": {"safe_paths": ["baseline.docx"], "max_file_bytes": 1024},
            "fallback_secret_allowlist": [],
            "gitleaks_allowlist": gitleaks_allowlist or [],
        }
        path = self.tmp / f"policy-{head_sha[:8]}-{uuid4()}.json"
        path.write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
        return path

    def source_overlay_policy_from_base(
        self,
        *,
        base_policy: Path,
        base_sha: str,
        source_sha: str,
        allowed_paths: list[str] | None = None,
    ) -> Path:
        data = json.loads(base_policy.read_text(encoding="utf-8"))
        data["one_time_baseline_alignment"]["expected_base_sha"] = base_sha
        data["one_time_baseline_alignment"]["expected_head_sha"] = source_sha
        data["one_time_baseline_alignment"]["source_overlay"] = {
            "approved_application_source_sha": source_sha,
            "allowed_paths": allowed_paths or [
                ".github/CODEOWNERS",
                ".github/actionlint.yaml",
                ".github/workflows/pr-qa.yml",
            ],
            "paths": {
                ".github/CODEOWNERS": {"source": "absent", "candidate": "base"},
                ".github/actionlint.yaml": {"source": "present", "candidate": "base"},
                ".github/workflows/pr-qa.yml": {
                    "source": "absent",
                    "old_ref": "pr-qa-v1-rc5",
                    "new_ref": "pr-qa-v1-rc13",
                    "uses": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml",
                },
            },
        }
        data["one_time_baseline_alignment"]["environment_files"]["safe_paths"] = sorted(
            set(data["one_time_baseline_alignment"]["environment_files"].get("safe_paths", []))
            | {".env.testing.example", ".env.uat.template"}
        )
        data["one_time_baseline_alignment"]["environment_files"]["required_markers_by_path"].update(
            {
                ".env.testing.example": [
                    "APP_ENV=testing",
                    "APP_KEY=base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                    "HEALTH_WORKER_GOOGLE_ROUTES_API_KEY=",
                ],
                ".env.uat.template": [
                    "Placeholder-only. Do not commit real UAT secrets.",
                    "APP_KEY=<required_laravel_app_key>",
                    "JWT_SECRET=<required_jwt_secret>",
                ],
            }
        )
        data["one_time_baseline_alignment"]["fallback_secret_inherited_false_positive_paths"] = [
            "public/assest/plugins/codemirror/**",
            "tests/Feature/InheritedFixturePasswordTest.php",
        ]
        data["one_time_baseline_alignment"]["fallback_secret_inherited_false_positive_labels"] = [
            "generic credential assignment"
        ]
        path = self.tmp / f"policy-source-overlay-{source_sha[:8]}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path

    def baseline_overlay_policy_for(
        self,
        *,
        base_sha: str,
        source_sha: str,
        new_ref: str = "pr-qa-v1-rc13",
        enabled: bool = True,
        expires_after: str = "2099-12-31T23:59:59Z",
    ) -> Path:
        policy = self.baseline_policy_for(
            base_sha=base_sha,
            head_sha=source_sha,
            enabled=enabled,
            expires_after=expires_after,
            minimum_changed_files=1,
        )
        data = json.loads(policy.read_text(encoding="utf-8"))
        data["one_time_baseline_alignment"]["source_overlay"] = {
            "approved_application_source_sha": source_sha,
            "allowed_paths": [
                ".github/CODEOWNERS",
                ".github/actionlint.yaml",
                ".github/workflows/pr-qa.yml",
            ],
            "paths": {
                ".github/CODEOWNERS": {"source": "absent", "candidate": "base"},
                ".github/actionlint.yaml": {"source": "present", "candidate": "base"},
                ".github/workflows/pr-qa.yml": {
                    "source": "absent",
                    "old_ref": "pr-qa-v1-rc5",
                    "new_ref": new_ref,
                    "uses": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml",
                },
            },
        }
        path = self.tmp / f"policy-overlay-{source_sha[:8]}-{uuid4()}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path

    def branch_alignment_policy_for(
        self,
        *,
        base_sha: str,
        head_sha: str,
        merge_sha: str,
        target_sha: str,
        source_branch: str = "chore/align-main-into-development",
        target_branch: str = "development",
        expires_after: str = "2099-12-31T23:59:59Z",
    ) -> Path:
        policy = self.baseline_overlay_policy_for(base_sha=base_sha, source_sha=target_sha, new_ref="pr-qa-v1-rc24")
        data = json.loads(policy.read_text(encoding="utf-8"))
        baseline = data["one_time_baseline_alignment"]
        data["one_time_branch_alignment"] = {
            **baseline,
            "enabled": True,
            "base_ref": target_branch,
            "head_ref": source_branch,
            "expected_base_sha": base_sha,
            "expected_head_sha": head_sha,
            "approved_target_tree_sha": target_sha,
            "expected_merge_commit_sha": merge_sha,
            "expected_merge_first_parent_sha": base_sha,
            "expected_merge_second_parent_sha": target_sha,
            "expires_after": expires_after,
            "minimum_changed_files": 1,
            "required_pr_body_marker": "ONE-TIME TELEMEDICINE BRANCH ANCESTRY ALIGNMENT AUTHORIZATION",
        }
        data["one_time_branch_alignment"]["source_overlay"] = {
            "approved_application_source_sha": target_sha,
            "allowed_paths": [
                ".github/workflows/pr-qa.yml",
            ],
            "paths": {
                ".github/workflows/pr-qa.yml": {
                    "source": "present",
                    "old_ref": "pr-qa-v1-rc13",
                    "new_ref": "pr-qa-v1-rc24",
                    "uses": "Synergie-ITCI/.github/.github/workflows/pr-qa.yml",
                },
            },
        }
        path = self.tmp / f"policy-branch-alignment-{head_sha[:8]}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path

    def init_telemedicine_overlay_repo(self, name: str = "telemedicine-source-overlay") -> tuple[Path, str, str]:
        repo = self.tmp / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "qa@example.invalid")
        self.git(repo, "config", "user.name", "QA Regression")
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(repo / ".github" / "actionlint.yaml", "self-hosted-runner:\n  labels:\n    - fleetos-uat\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc5\n",
        )
        self.write(repo / "README.md", "# old governance shell\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: governance shell")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-b", "staging-source")
        self.git(repo, "rm", "-q", ".github/CODEOWNERS", ".github/workflows/pr-qa.yml")
        (repo / "README.md").unlink()
        self.write(repo / ".github" / "actionlint.yaml", "self-hosted-runner:\n  labels:\n    - fleetos-uat\n")
        self.write(repo / "app" / "Http" / "Controllers" / "BaselineController.php", "<?php\nclass BaselineController {}\n")
        self.write(repo / "routes" / "api.php", "<?php\nRoute::get('/baseline', fn () => 'ok');\n")
        self.write(repo / "composer.json", json.dumps({"require": {}, "scripts": {"test": "echo ok"}}))
        self.write(repo / "composer.lock", json.dumps({"packages": [], "packages-dev": []}))
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: staging application source")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-b", "release/production-baseline-alignment-20260812")
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n",
        )
        self.git(repo, "add", ".github")
        self.git(repo, "commit", "-q", "-m", "ci: apply governed baseline overlay")
        return repo, base, source

    def init_inherited_content_repo(self, name: str = "telemedicine-inherited-content") -> tuple[Path, str, str]:
        repo, base, _ = self.init_telemedicine_overlay_repo(name)
        self.git(repo, "checkout", "-q", "staging-source")
        self.write(repo / ".env.testing.example", "APP_ENV=testing\nAPP_KEY=base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\nHEALTH_WORKER_GOOGLE_ROUTES_API_KEY=\n")
        self.write(repo / ".env.uat.template", "Placeholder-only. Do not commit real UAT secrets.\nAPP_KEY=<required_laravel_app_key>\nJWT_SECRET=<required_jwt_secret>\n")
        self.write(repo / ".github" / "workflows" / "deploy.yml", "name: Deploy\non: workflow_dispatch\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo production deploy review only\n")
        self.write(repo / "public" / "assest" / "plugins" / "bootstrap-slider" / "bootstrap-slider.js", "<<<<<<< not-a-real-conflict-in-vendored-fixture\n")
        self.write(repo / "app" / "LegacyWhitespace.php", "<?php\nclass LegacyWhitespace {    \n}\n")
        self.write(repo / "public" / "assest" / "plugins" / "codemirror" / "mode" / "factor" / "factor.js", "const token = \"not-a-live-secret-static-language-fixture\";\n")
        self.write(repo / "tests" / "Feature" / "InheritedFixturePasswordTest.php", "<?php\nconst PASSWORD = 'TelepathyReference#2026';\n")
        self.write_bytes(repo / "public" / "assest" / "plugins" / "fontawesome-free" / "webfonts" / "fa-solid-900.woff2", b"\x00font-fixture")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "legacy inherited content import")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-B", "release/production-baseline-alignment-20260812")
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n",
        )
        self.git(repo, "add", ".github")
        self.git(repo, "commit", "-q", "-m", "ci: apply governed baseline overlay")
        return repo, base, source

    def baseline_marker(self) -> str:
        return "\nONE-TIME TELEMEDICINE PRODUCTION BASELINE AUTHORIZATION\n"

    def branch_alignment_marker(self) -> str:
        return "\nONE-TIME TELEMEDICINE BRANCH ANCESTRY ALIGNMENT AUTHORIZATION\n"

    def programme_platform_marker(self) -> str:
        return "\nONE-TIME PROGRAMME PLATFORM DEVELOPMENT TO STAGING BASELINE AUTHORIZATION\n"

    def programme_platform_policy_for(
        self,
        *,
        base_sha: str,
        head_sha: str,
        base_ref: str = "staging",
        head_ref: str = "development",
        repository: str = "Synergie-ITCI/programme-management-platform",
        expires_after: str = "2099-12-31T23:59:59Z",
    ) -> Path:
        policy = json.loads((ROOT / "policy" / "pr-qa-policy.json").read_text(encoding="utf-8"))
        policy["one_time_baseline_alignment"] = {
            "enabled": True,
            "repository": repository,
            "base_ref": base_ref,
            "head_ref": head_ref,
            "expected_base_sha": base_sha,
            "expected_head_sha": head_sha,
            "expires_after": expires_after,
            "minimum_changed_files": 1,
            "required_pr_body_marker": "ONE-TIME PROGRAMME PLATFORM DEVELOPMENT TO STAGING BASELINE AUTHORIZATION",
            "relaxations": [
                "diff_size",
                "changed_file_count",
                "historical_branch_name",
                "historical_commit_volume",
                "historical_migration_count",
                "historical_protected_resources",
            ],
        }
        path = self.tmp / f"programme-platform-policy-{head_sha[:8]}.json"
        path.write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
        return path

    def install_fake_composer(self, *, audit_exit: int = 0, test_exit: int = 0) -> None:
        fake_composer = self.bin / "composer"
        fake_composer.write_text(
            f"""#!/usr/bin/env bash
case "$1" in
  install|validate|licenses)
    exit 0
    ;;
  audit)
    echo '{{"advisories":{{"demo/package":[{{"title":"Demo advisory"}}]}}}}'
    exit {audit_exit}
    ;;
  run)
    exit {test_exit}
    ;;
  *)
    exit 0
    ;;
esac
""",
            encoding="utf-8",
        )
        fake_composer.chmod(0o755)

    def install_fake_gitleaks_report(self, findings: list[dict]) -> None:
        fake_gitleaks = self.bin / "gitleaks"
        payload = json.dumps(findings)
        fake_gitleaks.write_text(
            f"""#!/usr/bin/env bash
report=""
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--report-path" ]; then
    report="$2"
    shift 2
  else
    shift
  fi
done
mkdir -p "$(dirname "$report")"
printf '%s\n' '{payload}' > "$report"
exit 1
""",
            encoding="utf-8",
        )
        fake_gitleaks.chmod(0o755)

    def install_nested_framework_fixture(self, repo: Path, relative_path: str, content: str) -> Path:
        framework = repo / ".pr-qa-framework"
        framework.mkdir()
        self.git(framework, "init", "-q")
        self.git(framework, "config", "user.email", "qa@example.invalid")
        self.git(framework, "config", "user.name", "QA Regression")
        fixture = framework / relative_path
        self.write(fixture, content)
        self.git(framework, "add", ".")
        self.git(framework, "commit", "-q", "-m", "test: add synthetic framework fixture")
        return fixture

    def install_fake_gitleaks_asserting_log_opts(self, expected: str) -> None:
        fake_gitleaks = self.bin / "gitleaks"
        fake_gitleaks.write_text(
            f"""#!/usr/bin/env bash
args="$*"
case "$args" in
  *"--log-opts {expected}"*)
    exit 0
    ;;
  *)
    echo "missing expected log opts: {expected}" >&2
    echo "$args" >&2
    exit 1
    ;;
esac
""",
            encoding="utf-8",
        )
        fake_gitleaks.chmod(0o755)

    def install_fake_gitleaks_asserting_content_delta_scan(self) -> None:
        fake_gitleaks = self.bin / "gitleaks"
        fake_gitleaks.write_text(
            """#!/usr/bin/env bash
args="$*"
case "$args" in
  *"--no-git"* )
    ;;
  *)
    echo "missing --no-git content scan mode" >&2
    echo "$args" >&2
    exit 1
    ;;
esac
case "$args" in
  *"--log-opts"* )
    echo "unexpected history log opts for canonical promotion content scan" >&2
    echo "$args" >&2
    exit 1
    ;;
esac
exit 0
""",
            encoding="utf-8",
        )
        fake_gitleaks.chmod(0o755)

    def test_saurabh_authored_pr_allows_green_without_independent_review(self) -> None:
        repo, base = self.init_repo("saurabh-no-review-green")
        self.write(repo / "README.md", "# regression\n\nSaurabh-authored governance correction.\n")
        self.commit(repo, "docs: update regression readme")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="staging",
            pr_author="SaurabhVermaIN",
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "PASS")
        self.assertTrue(any("SaurabhVermaIN is exempt from independent human review for a main-target PR" in result["message"] for result in report_json["results"]))

    def test_saurabh_authored_pr_remains_blocked_when_qa_fails(self) -> None:
        repo, base = self.init_repo("saurabh-qa-fail")
        self.write(repo / ".github" / "pr-qa.yml", "version: 1\ngates:\n  tests: false\n")
        self.commit(repo, "chore: attempt mandatory qa bypass")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            pr_author="SaurabhVermaIN",
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["overall_result"], "FAIL")
        self.assertIn("Mandatory gate `tests` cannot be disabled", report)

    def test_saurabh_authored_pr_remains_blocked_when_security_fails(self) -> None:
        repo, base = self.init_repo("saurabh-security-fail")
        self.write(repo / ".env", "PASSWORD=\"super-secret-value\"\n")
        self.commit(repo, "feat: add env")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            pr_author="SaurabhVermaIN",
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["overall_result"], "FAIL")
        self.assertIn("environment file committed", report)

    def test_saurabh_authored_pr_remains_blocked_with_merge_conflict(self) -> None:
        repo, base = self.init_repo("saurabh-conflict")
        self.write(repo / "README.md", "# regression\n\nConflicting change.\n")
        self.commit(repo, "docs: update conflict fixture")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="staging",
            pr_author="SaurabhVermaIN",
            review_policy={"mergeable": False, "merge_conflict": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "FAIL")
        self.assertIn("Pull request has merge conflicts", report)

    def test_feature_to_development_requires_no_human_review(self) -> None:
        repo, base = self.init_repo("feature-development-no-review")
        self.write(repo / "README.md", "# regression\n\nFeature to development.\n")
        self.commit(repo, "docs: update feature fixture")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="development",
            head_ref="feature/regression",
            pr_author="dev.raveesh.yadav",
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "PASS")
        self.assertTrue(any("Human review is not required for this branch transition" in result["message"] for result in report_json["results"]))

    def test_feature_pr_with_one_linear_commit_passes_repository_hygiene(self) -> None:
        repo, base = self.init_repo("feature-one-linear-commit")
        self.write(repo / "README.md", "# regression\n\nOne linear commit.\n")
        self.commit(repo, "docs: add one linear change")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="development",
            head_ref="feature/regression",
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertTrue(
            any(result["message"] == "No accidental merge commits detected." for result in report_json["results"])
        )

    def test_feature_pr_with_multiple_linear_commits_passes_repository_hygiene(self) -> None:
        repo, base = self.init_repo("feature-multiple-linear-commits")
        for index in range(1, 4):
            self.write(repo / f"linear-{index}.txt", f"linear change {index}\n")
            self.commit(repo, f"docs: add linear change {index}")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="development",
            head_ref="feature/regression",
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertTrue(
            any(result["message"] == "No accidental merge commits detected." for result in report_json["results"])
        )

    def test_development_to_staging_requires_no_human_review(self) -> None:
        repo, base = self.init_repo("development-staging-no-review")
        self.write(repo / "README.md", "# regression\n\nDevelopment to staging.\n")
        self.commit(repo, "docs: update staging fixture")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="staging",
            head_ref="development",
            pr_author="dev.raveesh.yadav",
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "PASS")
        self.assertTrue(any("Human review is not required for this branch transition" in result["message"] for result in report_json["results"]))

    def test_standard_promotion_preflights_enforce_canonical_branch_matrix(self) -> None:
        cases = [
            ("synergie-quality-gate.yml", "development", "feature/work", 0),
            ("synergie-quality-gate.yml", "staging", "development", 0),
            ("synergie-quality-gate.yml", "staging", "feature/work", 1),
            ("synergie-production-gate.yml", "main", "staging", 0),
            ("synergie-production-gate.yml", "main", "feature/work", 1),
            ("synergie-production-gate.yml", "main", "development", 1),
        ]

        for workflow, base_ref, head_ref, expected_code in cases:
            with self.subTest(workflow=workflow, base_ref=base_ref, head_ref=head_ref):
                completed = self.run_promotion_preflight(workflow, base_ref, head_ref)
                self.assertEqual(completed.returncode, expected_code, completed.stdout + completed.stderr)

    def test_standard_branch_caller_separates_merge_gates_from_deployment(self) -> None:
        caller = (ROOT / "workflow-templates" / "synergie-branch-governance.yml").read_text(encoding="utf-8")

        self.assertIn("branches:\n      - staging\n      - main", caller)
        self.assertIn("allowed-staging-sources: development", caller)
        self.assertIn("allowed-production-sources: staging", caller)
        self.assertNotIn("workflow_dispatch:", caller)
        self.assertNotIn("push:", caller)
        self.assertNotIn("deploy", caller.lower())

    def test_noncanonical_promotion_guidance_retargets_the_same_pr(self) -> None:
        engine = load_engine_module()

        feature_to_staging = engine.developer_branch_alignment_action("feature/work", "staging")
        feature_to_main = engine.developer_branch_alignment_action("feature/work", "main")
        development_to_main = engine.developer_branch_alignment_action("development", "main")

        self.assertIn("Retarget this same PR to `development`", feature_to_staging)
        self.assertIn("Retarget this same PR to `development`", feature_to_main)
        self.assertIn("Retarget this same PR to `staging`", development_to_main)
        for action in (feature_to_staging, feature_to_main, development_to_main):
            self.assertIn("do not create a replacement PR", action)

    def test_saksham_reconciliation_exception_requires_exact_inherited_staging_history(self) -> None:
        engine = load_engine_module()
        staging_sha = "dccc80c2bf1c1de578bd3f940743c62d7b45bc80"
        head_sha = "f9c6e71ddbf1f2936bda070eb65b302c8d5aee27"
        previous_head_sha = "cc58fe386a8c9b4e6beacb18858f271bd6048484"
        development_sha = "89c087ef483235f4d936a9d4f0e5162f8fe5e3c5"
        ctx = SimpleNamespace(
            repo=self.tmp,
            base_ref="development",
            head_ref="reconcile/staging-history-into-development",
            event={"pull_request": {"number": 210}},
        )
        history = ["inherited-merge-1", "inherited-merge-2"]
        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/saksham"),
            mock.patch.object(engine, "resolve_head_sha", return_value=head_sha),
            mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value=staging_sha),
            mock.patch.object(engine, "commit_is_ancestor", return_value=True),
            mock.patch.object(engine, "git_lines", side_effect=[[f"{previous_head_sha} {development_sha}"], [head_sha], history]),
        ):
            self.assertTrue(engine.exact_saksham_staging_reconciliation(ctx, {}, history + [head_sha]))
        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/saksham"),
            mock.patch.object(engine, "resolve_head_sha", return_value=head_sha),
            mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value=staging_sha),
            mock.patch.object(engine, "commit_is_ancestor", return_value=True),
            mock.patch.object(engine, "git_lines", side_effect=[[f"{previous_head_sha} {development_sha}"], [head_sha, "new-feature-merge"], history]),
        ):
            self.assertFalse(engine.exact_saksham_staging_reconciliation(ctx, {}, history))
        ctx.event["pull_request"]["number"] = 211
        self.assertFalse(engine.exact_saksham_staging_reconciliation(ctx, {}, history))

    def test_saksham_main_staging_alignment_requires_exact_merge_and_paths(self) -> None:
        engine = load_engine_module()
        staging_sha = "106e8e49da87673063f729c4e62a733f482aa92a"
        main_sha = "9b165bd52caaa487a426d24fb18a9755d2519e64"
        head_sha = "38354d45e94ee61e12f6499b33c2842970fc9dd2"
        ctx = SimpleNamespace(
            repo=self.tmp,
            base_ref="staging",
            head_ref="align/main-into-staging-for-022",
            changed_files=["application/models/applicantmodel.php", "scripts/run_migrations.php"],
            event={"pull_request": {"number": 211}},
        )
        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/saksham"),
            mock.patch.object(engine, "resolve_head_sha", return_value=head_sha),
            mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value=staging_sha),
            mock.patch.object(engine, "resolve_fresh_origin_main_tip", return_value=main_sha),
            mock.patch.object(engine, "git_lines", return_value=[f"{staging_sha} {main_sha}"]),
        ):
            self.assertTrue(engine.exact_saksham_main_staging_alignment(ctx, {}, [head_sha]))
            self.assertFalse(engine.exact_saksham_main_staging_alignment(ctx, {}, [head_sha, "extra-merge"]))
            ctx.changed_files.append("application/config/database.php")
            self.assertFalse(engine.exact_saksham_main_staging_alignment(ctx, {}, [head_sha]))
            ctx.changed_files.pop()
            ctx.event["pull_request"]["number"] = 212
            self.assertFalse(engine.exact_saksham_main_staging_alignment(ctx, {}, [head_sha]))

    def test_lms_pr101_reconciliation_requires_exact_protected_merge_and_tree(self) -> None:
        engine = load_engine_module()
        staging = "4c077a47868439d47d3cdf88cf883f58e9da1b1c"
        main = "f3afcad4a1ca6d22c54f88e7dd04600eb1dd3606"
        merge = "22e288a515742da4b72a25488f23e8ed49c03faa"
        caller = "8d0c7deb717751231373786aad2519ffbaa082df"
        head = "70f70f3e842ebea872704a265b1f6de9ae40cc63"
        tree = "60e1a5b73f312dd53d7232d3ca46ea76a6a39d37"
        ctx = SimpleNamespace(
            repo=self.tmp,
            base_ref="staging",
            head_ref="reconcile/pr95-main-history",
            event={"pull_request": {"number": 101}},
        )
        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/synergielms.com"),
            mock.patch.object(engine, "resolve_head_sha", return_value=head),
            mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value=staging),
            mock.patch.object(engine, "git_lines", side_effect=lambda _repo, args: [f"{staging} {main}"] if args[-1] == merge else ([merge] if args[-1] == caller else [caller])),
            mock.patch.object(engine, "commit_is_ancestor", return_value=True),
            mock.patch.object(engine, "run_git", return_value=tree),
        ):
            check = engine.exact_lms_pr101_main_staging_reconciliation
            self.assertTrue(check(ctx, {}, [merge]))
            self.assertFalse(check(ctx, {}, [merge, "unrelated-merge"]))
            ctx.event["pull_request"]["number"] = 102
            self.assertFalse(check(ctx, {}, [merge]))
            ctx.event["pull_request"]["number"] = 101
            with mock.patch.object(engine, "run_git", return_value="different-tree"):
                self.assertFalse(check(ctx, {}, [merge]))
            with mock.patch.object(engine, "git_lines", side_effect=[["different parents"], [merge], [caller]]):
                self.assertFalse(check(ctx, {}, [merge]))

    def test_lms_pr96_reconciliation_requires_exact_protected_merge_and_tree(self) -> None:
        engine = load_engine_module()
        development = "9d48cdec23574e9c7b8c3f0a957f2d735812a46b"
        staging = "0129d7806fe064e5d59dcc754bb28467bf3ea896"
        merge = "a66edc91a4d21256bb392d3ffbeda18f7544ec26"
        head = "cdaf4858f1faff6955e41431cbcd813cbf43236f"
        tree = "da2127e737552181b1e26b617eb1633eb5a55dce"
        ctx = SimpleNamespace(
            repo=self.tmp,
            base_ref="development",
            head_ref="reconcile/pr95-staging-history",
            event={"pull_request": {"number": 96}},
        )
        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/synergielms.com"),
            mock.patch.object(engine, "resolve_head_sha", return_value=head),
            mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value=staging),
            mock.patch.object(engine, "git_lines", return_value=[f"{development} {staging}"]),
            mock.patch.object(engine, "commit_is_ancestor", return_value=True),
            mock.patch.object(engine, "run_git", return_value=tree),
        ):
            check = engine.exact_lms_pr96_staging_reconciliation
            self.assertTrue(check(ctx, {}, [merge]))
            self.assertFalse(check(ctx, {}, [merge, "unrelated-merge"]))
            ctx.event["pull_request"]["number"] = 97
            self.assertFalse(check(ctx, {}, [merge]))
            ctx.event["pull_request"]["number"] = 96
            with mock.patch.object(engine, "run_git", return_value="different-tree"):
                self.assertFalse(check(ctx, {}, [merge]))
            with mock.patch.object(engine, "git_lines", return_value=["different parents"]):
                self.assertFalse(check(ctx, {}, [merge]))

    def test_saksham_approval_reconciliation_requires_exact_protected_merge(self) -> None:
        engine = load_engine_module()
        staging = "546566d8d3a5cf4376804ed538ccf29520d5110d"
        main = "f91c235fe674b82ae2e60ab9e38e6273b694d22b"
        head = "1a2bda59085f50f3534d03755cc7b53a86006670"
        tree = "214ae7936de5ad804e6e2ebd558477e5b83e4df1"
        ctx = SimpleNamespace(
            repo=self.tmp,
            base_ref="staging",
            head_ref="reconcile/main-into-staging-approval-20261126",
            changed_files=["tests/disbursement_eligibility.php"],
            event={"pull_request": {"number": 222}},
        )

        def lines(_repo, args):
            return [f"{staging} {main}"] if args[-1] == head else []

        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/saksham"),
            mock.patch.object(engine, "resolve_head_sha", return_value=head),
            mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value=staging),
            mock.patch.object(engine, "resolve_fresh_origin_main_tip", return_value=main),
            mock.patch.object(engine, "git_lines", side_effect=lines),
            mock.patch.object(engine, "run_git", return_value=tree),
        ):
            check = engine.exact_saksham_approval_main_staging_reconciliation
            self.assertTrue(check(ctx, {}, [head]))
            self.assertFalse(check(ctx, {}, [head, "extra-merge"]))
            ctx.changed_files.append("application/config/database.php")
            self.assertFalse(check(ctx, {}, [head]))
            ctx.changed_files.pop()
            ctx.event["pull_request"]["number"] = 223
            self.assertFalse(check(ctx, {}, [head]))
            ctx.event["pull_request"]["number"] = 222
            with mock.patch.object(engine, "run_git", return_value="wrong-tree"):
                self.assertFalse(check(ctx, {}, [head]))
            with mock.patch.object(engine, "git_lines", return_value=["wrong-parent"]):
                self.assertFalse(check(ctx, {}, [head]))

    def test_mobilekids_reconciliation_requires_exact_protected_heads_and_tree(self) -> None:
        engine = load_engine_module()
        staging_sha = "e73ccfdeb515201c10844c57668e8048829c2aa4"
        main_sha = "5ed085388f9bc8879c353f06a698133551efd289"
        merge_sha = "66694ce6637a2848ec5804c4db026182ad2a7cd6"
        head_sha = "1fd542e97e546607e84a62f2bdadef70740f6b93"
        tree_sha = "a70a4602659a1b262a79213067a3d43abb71bbdb"
        ctx = SimpleNamespace(
            repo=self.tmp,
            base_ref="staging",
            head_ref="reconcile/main-into-staging-pr14",
            event={"pull_request": {"number": 15}},
        )
        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/mobilekids.synergieinsights.in"),
            mock.patch.object(engine, "resolve_head_sha", return_value=head_sha),
            mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value=staging_sha),
            mock.patch.object(engine, "resolve_fresh_origin_main_tip", return_value=main_sha),
            mock.patch.object(engine, "git_lines", side_effect=lambda _repo, args: [merge_sha] if args[-1] == head_sha else [f"{staging_sha} {main_sha}"]),
            mock.patch.object(engine, "run_git", return_value=tree_sha),
        ):
            self.assertTrue(engine.exact_mobilekids_main_staging_reconciliation(ctx, {}, [merge_sha]))
            self.assertFalse(engine.exact_mobilekids_main_staging_reconciliation(ctx, {}, [merge_sha, "unrelated-merge"]))
            ctx.event["pull_request"]["number"] = 16
            self.assertFalse(engine.exact_mobilekids_main_staging_reconciliation(ctx, {}, [merge_sha]))
            ctx.event["pull_request"]["number"] = 15
            with mock.patch.object(engine, "git_lines", return_value=["wrong-parent"]):
                self.assertFalse(engine.exact_mobilekids_main_staging_reconciliation(ctx, {}, [merge_sha]))
            with mock.patch.object(engine, "run_git", return_value="other-tree"):
                self.assertFalse(engine.exact_mobilekids_main_staging_reconciliation(ctx, {}, [merge_sha]))

    def test_scholarships_pr68_reconciliation_is_exact_and_tree_preserving(self) -> None:
        engine = load_engine_module()
        development_sha = "da1d5b78e4a34512a6584c7f4ba4e6d4a990ebd3"
        main_sha = "6c4493cc0c80734a2c44a356e8620c225d3fa6dd"
        head_sha = "c99aa25f31af725ba4b46922ff669810eb67eb0c"
        ctx = SimpleNamespace(
            repo=self.tmp, base_ref="development", head_ref="reconcile/main-into-development",
            changed_files=["deploy/production-release.sh"],
            event={"pull_request": {"number": 68, "head": {"sha": head_sha}}},
        )
        def fake_git(repo, args):
            if args[-1] == "HEAD^{commit}":
                return head_sha
            if args[-1] in (f"{head_sha}^{{tree}}", f"{main_sha}^{{tree}}"):
                return "same-tree"
            return ""
        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/scholarships"),
            mock.patch.object(engine, "resolve_fresh_origin_development_tip", return_value=development_sha),
            mock.patch.object(engine, "resolve_fresh_origin_main_tip", return_value=main_sha),
            mock.patch.object(engine, "git_lines", return_value=[f"{development_sha} {main_sha}"]),
            mock.patch.object(engine, "run_git", side_effect=fake_git),
        ):
            self.assertTrue(engine.exact_scholarships_main_development_reconciliation(ctx))
            self.assertEqual(engine.gate_deployment_safety(ctx, {}).pop().status, "WARNING")
            ctx.event["pull_request"]["number"] = 69
            self.assertFalse(engine.exact_scholarships_main_development_reconciliation(ctx))
            ctx.event["pull_request"]["number"] = 68
            ctx.event["pull_request"]["head"]["sha"] = "other-head"
            self.assertFalse(engine.exact_scholarships_main_development_reconciliation(ctx))
            ctx.event["pull_request"]["head"]["sha"] = head_sha
            with mock.patch.object(engine, "git_lines", return_value=[f"{development_sha} other-main"]):
                self.assertFalse(engine.exact_scholarships_main_development_reconciliation(ctx))
            with mock.patch.object(engine, "run_git", side_effect=lambda repo, args: "different-tree" if args[-1] == f"{main_sha}^{{tree}}" else fake_git(repo, args)):
                self.assertFalse(engine.exact_scholarships_main_development_reconciliation(ctx))

    def test_scholarships_pr70_promotion_requires_exact_lineage_and_three_files(self) -> None:
        engine = load_engine_module()
        staging_sha = "1379352d5ef26cc7e867e52185315083ec63eebe"
        main_sha = "6c4493cc0c80734a2c44a356e8620c225d3fa6dd"
        development_sha = "6661d6c04d6fe6ab08cae016dcdba7a36c5a3723"
        paths = [
            "application/views/home/ApplicationNewReg.php",
            "application/views/home/Index.php",
            "database/migrations/2026_11_17_raise_query.sql",
        ]
        ctx = SimpleNamespace(
            repo=self.tmp, base_ref="staging", head_ref="development",
            changed_files=["deploy/production-release.sh"],
            event={"pull_request": {"number": 70, "head": {"sha": development_sha}}},
        )
        with (
            mock.patch.object(engine, "resolve_repository_name", return_value="Synergie-ITCI/scholarships"),
            mock.patch.object(engine, "resolve_fresh_origin_staging_tip", return_value=staging_sha),
            mock.patch.object(engine, "resolve_fresh_origin_main_tip", return_value=main_sha),
            mock.patch.object(engine, "resolve_fresh_origin_development_tip", return_value=development_sha),
            mock.patch.object(engine, "run_git", return_value=development_sha),
            mock.patch.object(engine, "commit_is_ancestor", return_value=True),
            mock.patch.object(engine, "git_lines", return_value=paths),
        ):
            self.assertTrue(engine.exact_scholarships_development_staging_promotion(ctx))
            self.assertEqual(engine.gate_deployment_safety(ctx, {}).pop().status, "WARNING")
            with mock.patch.object(engine, "git_lines", return_value=paths + ["deploy/production-release.sh"]):
                self.assertFalse(engine.exact_scholarships_development_staging_promotion(ctx))
            with mock.patch.object(engine, "commit_is_ancestor", return_value=False):
                self.assertFalse(engine.exact_scholarships_development_staging_promotion(ctx))
            ctx.event["pull_request"]["number"] = 71
            self.assertFalse(engine.exact_scholarships_development_staging_promotion(ctx))

    def test_feature_pr_still_blocks_accidental_merge_commit(self) -> None:
        repo, base = self.init_repo("feature-merge-commit")
        self.write(repo / "feature.txt", "feature change\n")
        self.commit(repo, "feat: add feature change")
        self.git(repo, "checkout", "-q", "-b", "feature/side-branch", base)
        self.write(repo / "side.txt", "side change\n")
        self.commit(repo, "feat: add side change")
        self.git(repo, "checkout", "-q", "feature/regression")
        self.git(repo, "merge", "--no-ff", "-m", "Merge side branch", "feature/side-branch")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_tree_neutral_ancestry_merge_commit_is_allowed(self) -> None:
        repo, base = self.init_repo("tree-neutral-ancestry-merge")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "staging-lineage.txt", "historical staging lineage\n")
        self.commit(repo, "chore: preserve staging lineage")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.attach_origin_with_staging(repo, "tree-neutral-origin.git")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        development_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "chore/resolve-pr82-prqa-conflict", "development")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: record staging ancestry", "staging")
        merge_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.assertEqual(self.git(repo, "show", "-s", "--format=%P", merge_sha).stdout.count(" "), 1)
        self.assertEqual(self.git(repo, "diff", "--name-only", f"{merge_sha}^1..{merge_sha}").stdout.strip(), "")
        self.assertEqual(self.git(repo, "show", "-s", "--format=%P", merge_sha).stdout.split()[1], staging_sha)
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/resolve-pr82-prqa-conflict",
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertTrue(
            any(
                result["gate"] == "Repository Hygiene"
                and result["message"] == "Only intentional tree-neutral ancestry reconciliation merge commits detected."
                for result in report_json["results"]
            )
        )

    def test_tree_neutral_ancestry_merge_blocks_arbitrary_second_parent(self) -> None:
        repo, base = self.init_repo("tree-neutral-arbitrary-second-parent")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "staging-lineage.txt", "expected staging lineage\n")
        self.commit(repo, "chore: preserve staging lineage")
        self.attach_origin_with_staging(repo, "tree-neutral-arbitrary-origin.git")
        self.git(repo, "checkout", "-q", "-b", "unrelated-lineage", base)
        self.write(repo / "unrelated.txt", "unrelated second-parent lineage\n")
        self.commit(repo, "chore: preserve unrelated lineage")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        development_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "chore/resolve-pr82-prqa-conflict", "development")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: record unrelated ancestry", "unrelated-lineage")
        merge_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.assertEqual(self.git(repo, "diff", "--name-only", f"{merge_sha}^1..{merge_sha}").stdout.strip(), "")
        self.assertNotEqual(self.git(repo, "show", "-s", "--format=%P", merge_sha).stdout.split()[1], self.git(repo, "rev-parse", "origin/staging").stdout.strip())
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/resolve-pr82-prqa-conflict",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_tree_neutral_ancestry_merge_blocks_stale_staging_parent(self) -> None:
        repo, base = self.init_repo("tree-neutral-stale-staging")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "staging-lineage.txt", "old staging lineage\n")
        self.commit(repo, "chore: preserve old staging lineage")
        old_staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.attach_origin_with_staging(repo, "tree-neutral-stale-origin.git")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        development_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "chore/resolve-pr82-prqa-conflict", "development")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: record stale staging ancestry", "staging")
        merge_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "staging")
        self.write(repo / "new-staging-tip.txt", "new staging lineage\n")
        self.commit(repo, "chore: advance staging lineage")
        self.git(repo, "push", "-q", "origin", "staging")
        self.git(repo, "checkout", "-q", "chore/resolve-pr82-prqa-conflict")

        self.assertEqual(self.git(repo, "show", "-s", "--format=%P", merge_sha).stdout.split()[1], old_staging_sha)
        self.assertNotEqual(old_staging_sha, self.git(repo, "rev-parse", "origin/staging").stdout.strip())
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/resolve-pr82-prqa-conflict",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_tree_neutral_ancestry_merge_fails_closed_without_staging_ref(self) -> None:
        repo, base = self.init_repo("tree-neutral-no-staging-ref")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "staging-lineage.txt", "local staging lineage only\n")
        self.commit(repo, "chore: preserve local staging lineage")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        development_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "chore/resolve-pr82-prqa-conflict", "development")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: record local staging ancestry", "staging")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/resolve-pr82-prqa-conflict",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_main_to_staging_alignment_allows_current_gate_c_merge(self) -> None:
        repo, base = self.init_repo("main-staging-gate-c-alignment")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge reviewed staging Gate C", "staging")
        gate_c_sha = self.git(repo, "rev-parse", "main").stdout.strip()
        self.attach_origin_with_main_and_staging(repo, "main-staging-gate-c-origin.git")

        self.assertEqual(self.git(repo, "diff", "--name-only", f"{gate_c_sha}^2..{gate_c_sha}").stdout.strip(), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="main",
            head_sha=gate_c_sha,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertTrue(
            any(
                result["gate"] == "Repository Hygiene"
                and result["message"] == "Only expected Gate C main-to-staging alignment merge commits detected."
                for result in report_json["results"]
            )
        )

    def test_temp_branch_to_staging_alignment_allows_current_main_gate_c_merge(self) -> None:
        repo, base = self.init_repo("temp-main-staging-gate-c-alignment")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge reviewed staging Gate C", "staging")
        main_sha = self.git(repo, "rev-parse", "main").stdout.strip()
        self.attach_origin_with_main_and_staging(repo, "temp-main-staging-gate-c-origin.git")
        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "-m", "chore: align main into staging", "main")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.assertEqual(self.git(repo, "show", "-s", "--format=%P", alignment_sha).stdout.split()[1], main_sha)
        self.assertEqual(self.git(repo, "diff", "--name-only", f"{alignment_sha}^1..{alignment_sha}").stdout.strip(), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-main-into-staging",
            head_sha=alignment_sha,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")

    def test_tree_neutral_main_to_staging_ancestry_alignment_passes(self) -> None:
        repo, base = self.init_repo("tree-neutral-main-staging-alignment")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "staging.txt", "validated staging tree\n")
        self.commit(repo, "chore: establish validated staging tree")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "main.txt", "divergent governed main ancestry\n")
        self.commit(repo, "chore: establish main ancestry")
        main_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.attach_origin_with_main_and_staging(repo, "tree-neutral-main-staging-origin.git")
        self.git(repo, "checkout", "-q", "-b", "chore/align-main-ancestor-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: align main ancestry into staging", "main")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.assertEqual(self.git(repo, "show", "-s", "--format=%P", alignment_sha).stdout.split(), [staging_sha, main_sha])
        self.assertEqual(self.git(repo, "rev-parse", f"{alignment_sha}^{{tree}}").stdout, self.git(repo, "rev-parse", f"{staging_sha}^{{tree}}").stdout)
        self.assertEqual(self.git(repo, "diff", "--name-only", f"{staging_sha}..{alignment_sha}").stdout.strip(), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-main-ancestor-into-staging",
            head_sha=alignment_sha,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS", report)
        self.assertTrue(
            any(
                result["gate"] == "Repository Hygiene"
                and result["message"] == "Only canonical tree-neutral ancestry alignment merge commits detected."
                for result in report_json["results"]
            )
        )

    def test_tree_neutral_main_to_staging_alignment_blocks_hidden_file_change(self) -> None:
        repo, base = self.init_repo("tree-neutral-main-staging-hidden-change")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "main.txt", "current main ancestry\n")
        self.commit(repo, "chore: establish main ancestry")
        self.attach_origin_with_main_and_staging(repo, "tree-neutral-main-staging-hidden-origin.git")
        self.git(repo, "checkout", "-q", "-b", "align/main-ancestor-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "--no-commit", "-s", "ours", "main")
        self.write(repo / "hidden-change.txt", "must remain blocked\n")
        self.git(repo, "add", "hidden-change.txt")
        self.git(repo, "commit", "-q", "-m", "chore: align main ancestry with hidden change")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="align/main-ancestor-into-staging",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_tree_neutral_alignment_does_not_allow_feature_merge_commit(self) -> None:
        repo, base = self.init_repo("tree-neutral-feature-merge-block")
        self.git(repo, "checkout", "-q", "-b", "side", base)
        self.write(repo / "side.txt", "side ancestry\n")
        self.commit(repo, "chore: create side ancestry")
        self.git(repo, "checkout", "-q", "feature/regression")
        self.write(repo / "feature.txt", "feature change\n")
        self.commit(repo, "feat: add feature change")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: accidental feature merge", "side")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="development",
            head_ref="feature/regression",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_tree_neutral_alignment_blocks_noncanonical_destination(self) -> None:
        repo, base = self.init_repo("tree-neutral-noncanonical-alignment")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "release destination tree\n")
        self.commit(repo, "chore: establish release destination")
        destination_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "main.txt", "current main ancestry\n")
        self.commit(repo, "chore: establish main ancestry")
        self.attach_origin_with_main_and_staging(repo, "tree-neutral-noncanonical-origin.git")
        self.git(repo, "checkout", "-q", "-b", "align/main-ancestor-into-release", "staging")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: align main ancestry into release", "main")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            destination_sha,
            static_only=True,
            base_ref="release",
            head_ref="align/main-ancestor-into-release",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_main_to_staging_alignment_blocks_content_changing_gate_c_merge(self) -> None:
        repo, base = self.init_repo("main-staging-content-changing-gate-c")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "main-only.txt", "unexpected main content\n")
        self.commit(repo, "feat: add unexpected main content")
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge reviewed staging Gate C", "staging")
        gate_c_sha = self.git(repo, "rev-parse", "main").stdout.strip()
        self.attach_origin_with_main_and_staging(repo, "main-staging-content-changing-origin.git")

        self.assertNotEqual(self.git(repo, "diff", "--name-only", f"{gate_c_sha}^2..{gate_c_sha}").stdout.strip(), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="main",
            head_sha=gate_c_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_temp_branch_to_staging_alignment_blocks_content_change(self) -> None:
        repo, base = self.init_repo("temp-main-staging-content-change")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge reviewed staging Gate C", "staging")
        self.attach_origin_with_main_and_staging(repo, "temp-main-staging-content-change-origin.git")
        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "--no-commit", "main")
        self.write(repo / "unexpected.txt", "unexpected alignment content\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: align main into staging")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.assertNotEqual(self.git(repo, "diff", "--name-only", f"{alignment_sha}^1..{alignment_sha}").stdout.strip(), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-main-into-staging",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_main_to_staging_alignment_blocks_unrelated_second_parent(self) -> None:
        repo, base = self.init_repo("main-staging-unrelated-second-parent")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "unrelated", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add unrelated matching content")
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge unrelated branch", "unrelated")
        main_sha = self.git(repo, "rev-parse", "main").stdout.strip()
        self.attach_origin_with_main_and_staging(repo, "main-staging-unrelated-origin.git")

        self.assertEqual(self.git(repo, "diff", "--name-only", f"{main_sha}^2..{main_sha}").stdout.strip(), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="main",
            head_sha=main_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_temp_branch_to_staging_alignment_blocks_unrelated_second_parent(self) -> None:
        repo, base = self.init_repo("temp-main-staging-unrelated-second-parent")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge reviewed staging Gate C", "staging")
        self.attach_origin_with_main_and_staging(repo, "temp-main-staging-unrelated-origin.git")
        self.git(repo, "checkout", "-q", "-b", "unrelated", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add unrelated matching content")
        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "-m", "chore: align unrelated into staging", "unrelated")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-main-into-staging",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_main_to_staging_alignment_blocks_stale_gate_c_merge(self) -> None:
        repo, base = self.init_repo("main-staging-stale-gate-c")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge reviewed staging Gate C", "staging")
        stale_gate_c_sha = self.git(repo, "rev-parse", "main").stdout.strip()
        self.attach_origin_with_main_and_staging(repo, "main-staging-stale-origin.git")
        self.write(repo / "main-advanced.txt", "main advanced\n")
        self.commit(repo, "chore: advance main after Gate C")
        self.git(repo, "push", "-q", "origin", "main")
        self.git(repo, "checkout", "-q", stale_gate_c_sha)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="main",
            head_sha=stale_gate_c_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_temp_branch_to_staging_alignment_blocks_stale_main_second_parent(self) -> None:
        repo, base = self.init_repo("temp-main-staging-stale-main")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge reviewed staging Gate C", "staging")
        self.attach_origin_with_main_and_staging(repo, "temp-main-staging-stale-main-origin.git")
        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "-m", "chore: align main into staging", "main")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "main")
        self.write(repo / "main-advanced.txt", "main advanced\n")
        self.commit(repo, "chore: advance main after alignment")
        self.git(repo, "push", "-q", "origin", "main")
        self.git(repo, "checkout", "-q", "chore/align-main-into-staging")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-main-into-staging",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_temp_branch_to_staging_alignment_blocks_non_staging_first_parent(self) -> None:
        repo, base = self.init_repo("temp-main-staging-wrong-first-parent")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add reviewed staging content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge reviewed staging Gate C", "staging")
        self.attach_origin_with_main_and_staging(repo, "temp-main-staging-wrong-first-origin.git")
        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-staging", base)
        self.write(repo / "release.txt", "reviewed staging content\n")
        self.commit(repo, "feat: add same content outside staging lineage")
        self.git(repo, "merge", "--no-ff", "-m", "chore: align main into staging", "main")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-main-into-staging",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_development_to_staging_allows_governed_noop_merge_commit(self) -> None:
        repo, base = self.init_repo("development-staging-promotion", profile="framework")
        self.write(repo / "README.md", "# regression\n\nGoverned promotion content.\n")
        self.commit(repo, "feat(governance): add promotion content")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        self.git(repo, "merge", "--no-ff", "-m", "promote(governance): merge reviewed feature to development", "feature/regression")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="staging",
            head_ref="development",
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertTrue(
            any(
                result["gate"] == "Repository Hygiene"
                and result["message"] == "Only governed branch-promotion merge commits detected."
                for result in report_json["results"]
            )
        )

    def test_development_to_staging_blocks_contentful_merge_commit(self) -> None:
        repo, base = self.init_repo("development-staging-contentful-merge", profile="framework")
        self.write(repo / "feature.txt", "feature change\n")
        self.commit(repo, "feat(governance): add feature change")
        self.git(repo, "checkout", "-q", "-b", "feature/side-branch", base)
        self.write(repo / "side.txt", "side change\n")
        self.commit(repo, "feat(governance): add side change")
        self.git(repo, "checkout", "-q", "-b", "development", "feature/regression")
        self.git(repo, "merge", "--no-ff", "-m", "feat(governance): merge side branch", "feature/side-branch")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="staging",
            head_ref="development",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")

    def test_tree_neutral_exception_blocks_moving_development_merge(self) -> None:
        repo, base = self.init_repo("moving-development-merge", profile="framework")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        self.write(repo / "app" / "ImportedFromDevelopment.php", "<?php\nreturn 'development';\n")
        self.commit(repo, "feat(governance): add development content")
        development_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "feature/gate-d-delivery", base)
        self.git(repo, "merge", "--no-ff", "-m", "chore: merge development into feature", "development")
        merge_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.assertNotEqual(self.git(repo, "diff", "--name-only", f"{merge_sha}^1..{merge_sha}").stdout.strip(), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="feature/gate-d-delivery",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_canonical_promotion_classifies_inherited_first_parent_history(self) -> None:
        repo, base = self.init_repo("canonical-promotion-inherited-history", profile="framework")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "feature.txt", "feature change\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "Legacy feature import")
        self.git(repo, "checkout", "-q", "-b", "feature/side-branch", base)
        self.write(repo / "side.txt", "side change\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "feat: add side branch content")
        self.git(repo, "checkout", "-q", "staging")
        self.git(repo, "merge", "--no-ff", "-m", "Merge side branch", "feature/side-branch")
        self.install_fake_gitleaks_asserting_content_delta_scan()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="main",
            head_ref="staging",
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "PASS")
        self.assertIn("Inherited branch-promotion commit messages predate current convention", report)
        self.assertIn("Inherited branch-promotion merge commits predate current promotion policy", report)
        self.assertIn("Inherited source commits have nonconforming subjects", report)
        self.assertIn("subject=Legacy feature import", report)
        self.assertTrue(
            any(
                result["gate"] == "Secrets"
                and result["message"] == "Gitleaks content-delta scan passed for canonical branch promotion."
                for result in report_json["results"]
            )
        )

    def test_canonical_promotion_content_delta_secret_still_fails(self) -> None:
        repo, base = self.init_repo("canonical-promotion-secret-delta", profile="framework")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "secret.txt", "token fixture\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "feat: add staged application content")
        self.install_fake_gitleaks_report(
            [
                {
                    "Description": "Generic API Key",
                    "File": "secret.txt",
                    "StartLine": 1,
                    "Fingerprint": "HEAD:secret.txt:generic-api-key",
                }
            ]
        )

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="main",
            head_ref="staging",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("Gitleaks detected secrets", report)

    def test_secret_report_groups_repeated_findings_without_suppressing_gate(self) -> None:
        repo, base = self.init_repo("grouped-secret-diagnostics")
        self.write(repo / "app.txt", "application change\n")
        self.commit(repo, "feat: add application change")
        self.install_fake_gitleaks_report([
            {
                "RuleID": "jwt",
                "File": "database/deleted.sql",
                "StartLine": index,
                "Fingerprint": f"old-commit:database/deleted.sql:jwt:{index}",
            }
            for index in range(1, 101)
        ])

        _, report, result, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(result["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("Unreviewed Gitleaks findings: 100", report)
        self.assertIn("PATH_ABSENT_AT_HEAD database/deleted.sql rule=jwt occurrences=100", report)
        self.assertIn("fingerprint=old-commit:database/deleted.sql:jwt:1", report)
        self.assertNotIn("deleted.sql:100", report)

    def test_unresolved_historical_exposure_blocks_only_reachable_candidate_history(self) -> None:
        engine = load_engine_module()
        repo, base = self.init_repo("historical-exposure")
        self.write(repo / "database" / "deleted.sql", "synthetic regression fixture\n")
        self.commit(repo, "test: add synthetic historical dump")
        exposure_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "rm", "-q", "database/deleted.sql")
        self.git(repo, "commit", "-q", "-m", "test: remove synthetic historical dump")
        entry = {
            "repository": "Synergie-ITCI/datamatics",
            "commit": exposure_sha,
            "path": "database/deleted.sql",
            "owner": "security/repository owner",
            "reason": "document disposition",
        }
        ctx = SimpleNamespace(
            repo=repo,
            event={"repository": {"full_name": "Synergie-ITCI/datamatics"}},
            policy={"unresolved_historical_secret_exposures": [entry]},
        )

        findings = engine.unresolved_historical_secret_exposures(ctx, {"base_sha": base})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].status, "FAIL")
        self.assertIn("HISTORICAL_UNRESOLVED", findings[0].details[0])
        self.assertEqual(engine.unresolved_historical_secret_exposures(ctx, {"base_sha": exposure_sha}), [])
        ctx.event["repository"]["full_name"] = "Synergie-ITCI/other-app"
        self.assertEqual(engine.unresolved_historical_secret_exposures(ctx, {"base_sha": base}), [])

    def test_immutable_nested_framework_test_fixture_secret_is_classified(self) -> None:
        repo, base = self.init_repo("framework-self-test-fixture")
        self.write(repo / "app.py", "print('candidate')\n")
        self.commit(repo, "feat: add candidate")
        self.install_nested_framework_fixture(
            repo,
            "tests/test_synthetic_secret.py",
            "SYNTHETIC_TOKEN = 'ghp_abcdefghijklmnopqrstuvwxyz123456'\n",
        )
        self.install_fake_gitleaks_report(
            [
                {
                    "RuleID": "github-pat",
                    "File": ".pr-qa-framework/tests/test_synthetic_secret.py",
                    "StartLine": 1,
                    "Fingerprint": ".pr-qa-framework/tests/test_synthetic_secret.py:github-pat:1",
                }
            ]
        )

        _, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING", report)
        self.assertIn("unchanged test fixture in the immutable nested PR-QA framework checkout", report)

    def test_modified_nested_framework_test_fixture_secret_fails_closed(self) -> None:
        repo, base = self.init_repo("modified-framework-self-test-fixture")
        self.write(repo / "app.py", "print('candidate')\n")
        self.commit(repo, "feat: add candidate")
        fixture = self.install_nested_framework_fixture(
            repo,
            "tests/test_synthetic_secret.py",
            "SYNTHETIC_TOKEN = 'fixture-value'\n",
        )
        self.write(fixture, "REAL_TOKEN = 'ghp_abcdefghijklmnopqrstuvwxyz123456'\n")
        self.install_fake_gitleaks_report(
            [
                {
                    "RuleID": "github-pat",
                    "File": ".pr-qa-framework/tests/test_synthetic_secret.py",
                    "StartLine": 1,
                    "Fingerprint": ".pr-qa-framework/tests/test_synthetic_secret.py:github-pat:1",
                }
            ]
        )

        _, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("Gitleaks detected secrets", report)

    def test_candidate_tracked_framework_lookalike_secret_fails_closed(self) -> None:
        repo, base = self.init_repo("tracked-framework-lookalike")
        path = ".pr-qa-framework/tests/test_synthetic_secret.py"
        self.write(repo / path, "REAL_TOKEN = 'ghp_abcdefghijklmnopqrstuvwxyz123456'\n")
        self.commit(repo, "test: add candidate-tracked lookalike")
        self.install_fake_gitleaks_report(
            [
                {
                    "RuleID": "github-pat",
                    "File": path,
                    "StartLine": 1,
                    "Fingerprint": f"{path}:github-pat:1",
                }
            ]
        )

        _, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("Gitleaks detected secrets", report)

    def test_alignment_pr_uses_first_parent_history_for_inherited_baseline_ancestry(self) -> None:
        repo, base = self.init_repo("alignment-first-parent-history", profile="framework")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        self.write(repo / "tests" / "Feature" / "InheritedHistorySecretTest.php", "<?php\nconst TOKEN_FIXTURE = 'historical-secret-token-value';\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "telemedicine-main baseline alignment (#30)")
        self.git(repo, "checkout", "-q", "-b", "chore/align-development-into-staging", base)
        self.git(repo, "merge", "--no-ff", "--no-commit", "development")
        self.git(repo, "rm", "-q", "-f", "tests/Feature/InheritedHistorySecretTest.php")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non: pull_request\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc26\n",
        )
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "Merge development baseline into staging")
        self.install_fake_gitleaks_asserting_log_opts(f"--first-parent {base}..HEAD")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "PASS")
        self.assertTrue(
            any(
                result["gate"] == "Repository Hygiene"
                and result["message"] == "Only governed ancestry-alignment merge commits detected."
                for result in report_json["results"]
            )
        )

    def test_alignment_pr_blocks_contentful_merge_commit(self) -> None:
        repo, base = self.init_repo("alignment-contentful-merge", profile="framework")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        self.write(repo / "app" / "Feature.php", "<?php\nreturn 'feature';\n")
        self.commit(repo, "feat: add application feature")
        self.git(repo, "checkout", "-q", "-b", "chore/align-development-into-staging", base)
        self.git(repo, "merge", "--no-ff", "-m", "Merge development into staging", "development")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_development_to_staging_tree_neutral_alignment_allows_inherited_history(self) -> None:
        repo, staging_sha, development_sha, historical_merge, alignment_sha = self.development_staging_alignment_repo(
            "development-staging-tree-neutral-alignment"
        )

        self.assertEqual(self.git(repo, "show", "-s", "--format=%P", alignment_sha).stdout.split(), [staging_sha, development_sha])
        self.assertEqual(self.git(repo, "diff", "--name-only", f"{alignment_sha}^1..{alignment_sha}").stdout.strip(), "")
        self.assertNotEqual(self.git(repo, "diff", "--name-only", f"{historical_merge}^1..{historical_merge}").stdout.strip(), "")
        self.assertNotEqual(self.git(repo, "diff", "--name-only", f"{historical_merge}^2..{historical_merge}").stdout.strip(), "")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
            head_sha=alignment_sha,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "PASS")
        self.assertTrue(
            any(
                result["gate"] == "Repository Hygiene"
                and result["message"] == "Only current development-to-staging tree-neutral alignment merge commits detected."
                for result in report_json["results"]
            )
        )

        # The historical content-changing merge remains auditable and still fails if proposed directly.
        self.git(repo, "checkout", "-q", historical_merge)
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            self.git(repo, "rev-parse", f"{historical_merge}^1").stdout.strip(),
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
            head_sha=historical_merge,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

        # After the tree-neutral alignment is merged, the same production first-parent range has no new merge commits.
        self.git(repo, "checkout", "-q", "staging")
        self.git(repo, "merge", "--ff-only", alignment_sha)
        self.git(repo, "push", "-q", "origin", "staging")
        self.git(repo, "checkout", "-q", "development")
        self.assertEqual(self.git(repo, "merge-base", "development", "origin/staging").stdout.strip(), development_sha)
        self.assertEqual(
            self.git(repo, "rev-list", "--first-parent", "--merges", "origin/staging..development").stdout.strip(),
            "",
        )

    def test_development_to_staging_alignment_fetch_failure_rejects_stale_staging_ref(self) -> None:
        repo, staging_sha, _, _, alignment_sha = self.development_staging_alignment_repo(
            "development-staging-stale-cached-staging-ref"
        )
        engine = load_engine_module()
        self.assertEqual(engine.resolve_fresh_origin_staging_tip(repo), staging_sha)
        self.git(repo, "push", "-q", "origin", ":staging")

        self.assertEqual(engine.resolve_fresh_origin_staging_tip(repo), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_development_to_staging_alignment_fetch_failure_rejects_stale_development_ref(self) -> None:
        repo, staging_sha, development_sha, _, alignment_sha = self.development_staging_alignment_repo(
            "development-staging-stale-cached-development-ref"
        )
        engine = load_engine_module()
        self.assertEqual(engine.resolve_fresh_origin_development_tip(repo), development_sha)
        self.git(repo, "push", "-q", "origin", ":development")

        self.assertEqual(engine.resolve_fresh_origin_development_tip(repo), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_github_https_tip_fetch_uses_ephemeral_auth_and_does_not_persist_token(self) -> None:
        repo, base = self.init_repo("github-https-auth-fetch")
        self.git(repo, "remote", "add", "origin", "https://github.com/Synergie-ITCI/example.git")
        self.git(repo, "update-ref", "refs/remotes/origin/staging", base)
        engine = load_engine_module()
        original_run = engine.subprocess.run
        fetch_commands: list[list[str]] = []
        old_token = os.environ.get("GH_TOKEN")
        os.environ["GH_TOKEN"] = "ghs_example_secret_token"

        def fake_run(args, *popenargs, **kwargs):
            if isinstance(args, list) and "fetch" in args:
                fetch_commands.append(args)
                return subprocess.CompletedProcess(args, 0, "", "")
            return original_run(args, *popenargs, **kwargs)

        try:
            with mock.patch.object(engine.subprocess, "run", side_effect=fake_run):
                self.assertEqual(engine.resolve_fresh_origin_staging_tip(repo), base)
        finally:
            if old_token is None:
                os.environ.pop("GH_TOKEN", None)
            else:
                os.environ["GH_TOKEN"] = old_token

        self.assertEqual(len(fetch_commands), 1)
        fetch_command = fetch_commands[0]
        self.assertIn("-c", fetch_command)
        self.assertTrue(any("http.https://github.com/.extraheader=AUTHORIZATION: basic " in arg for arg in fetch_command))
        self.assertFalse(any("ghs_example_secret_token" in arg for arg in fetch_command))
        self.assertNotIn("extraheader", self.git(repo, "config", "--get-regexp", "extraheader").stdout.lower())

    def test_github_https_tip_fetch_missing_or_failed_auth_rejects_stale_refs_without_token_leak(self) -> None:
        repo, base = self.init_repo("github-https-auth-fetch-fail-closed")
        self.git(repo, "remote", "add", "origin", "https://github.com/Synergie-ITCI/example.git")
        for branch in ("main", "staging", "development"):
            self.git(repo, "update-ref", f"refs/remotes/origin/{branch}", base)
        engine = load_engine_module()
        old_token = os.environ.pop("GH_TOKEN", None)
        try:
            self.assertEqual(engine.resolve_fresh_origin_main_tip(repo), "")
            self.assertEqual(engine.resolve_fresh_origin_staging_tip(repo), "")
            self.assertEqual(engine.resolve_fresh_origin_development_tip(repo), "")
        finally:
            if old_token is not None:
                os.environ["GH_TOKEN"] = old_token

        secret = "ghs_failed_secret_token"
        encoded = base64.b64encode(f"x-access-token:{secret}".encode("utf-8")).decode("ascii")
        os.environ["GH_TOKEN"] = secret
        original_run = engine.subprocess.run

        def fake_failed_fetch(args, *popenargs, **kwargs):
            if isinstance(args, list) and "fetch" in args:
                return subprocess.CompletedProcess(args, 1, f"stdout {secret}", f"stderr {encoded}")
            return original_run(args, *popenargs, **kwargs)

        stdout = StringIO()
        stderr = StringIO()
        try:
            with mock.patch.object(engine.subprocess, "run", side_effect=fake_failed_fetch):
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    self.assertEqual(engine.resolve_fresh_origin_staging_tip(repo), "")
        finally:
            if old_token is None:
                os.environ.pop("GH_TOKEN", None)
            else:
                os.environ["GH_TOKEN"] = old_token

        leaked = stdout.getvalue() + stderr.getvalue()
        self.assertNotIn(secret, leaked)
        self.assertNotIn(encoded, leaked)
        self.assertNotIn("extraheader", self.git(repo, "config", "--get-regexp", "extraheader").stdout.lower())

    def test_local_tip_fetch_still_works_without_github_token(self) -> None:
        repo, staging_sha, development_sha, _, _ = self.development_staging_alignment_repo(
            "local-tip-fetch-without-github-token"
        )
        old_token = os.environ.pop("GH_TOKEN", None)
        try:
            engine = load_engine_module()
            self.assertEqual(engine.resolve_fresh_origin_staging_tip(repo), staging_sha)
            self.assertEqual(engine.resolve_fresh_origin_development_tip(repo), development_sha)
        finally:
            if old_token is not None:
                os.environ["GH_TOKEN"] = old_token

    def test_development_to_staging_alignment_blocks_content_changes_and_stale_tips(self) -> None:
        repo, base = self.init_repo("development-staging-alignment-blockers", profile="framework")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        self.write(repo / "app" / "Feature.php", "<?php\nreturn 'development';\n")
        self.commit(repo, "feat: add development-only content")
        development_sha = self.git(repo, "rev-parse", "development").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.attach_origin_with_development_and_staging(repo, "development-staging-alignment-blockers-origin.git")

        self.git(repo, "checkout", "-q", "-b", "chore/align-development-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "-m", "chore: align development into staging", "development")
        content_changing_alignment = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.assertNotEqual(self.git(repo, "diff", "--name-only", f"{content_changing_alignment}^1..{content_changing_alignment}").stdout.strip(), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
            head_sha=content_changing_alignment,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

        repo, staging_sha, development_sha, _, alignment_sha = self.development_staging_alignment_repo(
            "development-staging-stale-tip-blockers"
        )
        self.git(repo, "checkout", "-q", "development")
        self.write(repo / "app" / "CurrentDevelopment.php", "<?php\nreturn 'current';\n")
        self.commit(repo, "feat: advance current development")
        self.git(repo, "push", "-q", "origin", "development")
        self.git(repo, "checkout", "-q", alignment_sha)
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
            head_sha=alignment_sha,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

        repo, staging_sha, _, _, alignment_sha = self.development_staging_alignment_repo(
            "development-staging-stale-staging-blocker"
        )
        self.git(repo, "checkout", "-q", "staging")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "chore: advance current staging")
        self.git(repo, "push", "-q", "origin", "staging")
        self.git(repo, "checkout", "-q", alignment_sha)
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging",
            head_sha=alignment_sha,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")

    def test_development_to_staging_alignment_blocks_wrong_parent_shape(self) -> None:
        repo, staging_sha, development_sha, _, alignment_sha = self.development_staging_alignment_repo(
            "development-staging-wrong-parent-shape"
        )
        self.git(repo, "checkout", "-q", "-b", "unrelated", staging_sha)
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "chore: unrelated lineage")
        self.git(repo, "checkout", "-q", "-B", "chore/align-unrelated-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: align unrelated into staging", "unrelated")
        unrelated_alignment = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-unrelated-into-staging",
            head_sha=unrelated_alignment,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")

        self.git(repo, "checkout", "-q", "-B", "chore/reversed-development-staging-alignment", development_sha)
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: reversed alignment", "staging")
        reversed_alignment = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/reversed-development-staging-alignment",
            head_sha=reversed_alignment,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")

        self.git(repo, "checkout", "-q", alignment_sha)
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-development-into-staging",
            head_sha=alignment_sha,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")

        self.git(repo, "checkout", "-q", "-B", "chore/align-development-into-staging-extra", alignment_sha)
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "chore: extra commit after alignment")
        extra_head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            staging_sha,
            static_only=True,
            base_ref="staging",
            head_ref="chore/align-development-into-staging-extra",
            head_sha=extra_head,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")

    def test_main_to_development_alignment_allows_inherited_main_lineage_merges(self) -> None:
        repo, development_sha, main_sha = self.main_development_direct_main_alignment_repo(
            "main-development-inherited-main-merges"
        )
        merge_commits = self.git(repo, "rev-list", "--first-parent", "--merges", f"{development_sha}..{main_sha}").stdout.split()
        self.assertGreaterEqual(len(merge_commits), 2)
        self.assertEqual(self.git(repo, "diff", "--name-only", f"{development_sha}..{main_sha}").stdout.strip(), "")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-main-into-development",
            head_sha=main_sha,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertTrue(
            any(
                result["gate"] == "Repository Hygiene"
                and result["message"] == "Only current main-to-development tree-neutral alignment merge commits detected."
                for result in report_json["results"]
            )
        )

    def test_main_to_development_tree_neutral_alignment_allows_current_main_history(self) -> None:
        repo, development_sha, main_sha, alignment_sha = self.main_development_alignment_repo(
            "main-development-tree-neutral-alignment"
        )

        self.assertEqual(self.git(repo, "show", "-s", "--format=%P", alignment_sha).stdout.split(), [development_sha, main_sha])
        self.assertEqual(self.git(repo, "diff", "--name-only", f"{alignment_sha}^1..{alignment_sha}").stdout.strip(), "")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-main-into-development",
            head_sha=alignment_sha,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertTrue(
            any(
                result["gate"] == "Repository Hygiene"
                and result["message"] == "Only current main-to-development tree-neutral alignment merge commits detected."
                for result in report_json["results"]
            )
        )

    def test_main_to_development_alignment_blocks_content_change(self) -> None:
        repo, base = self.init_repo("main-development-content-change", profile="framework")
        self.git(repo, "checkout", "-q", "-B", "development", base)
        development_sha = self.git(repo, "rev-parse", "development").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "app" / "OnlyMain.php", "<?php\nreturn 'main';\n")
        self.commit(repo, "feat: add main-only content")
        self.attach_origin_with_development_and_main(repo, "main-development-content-change-origin.git")

        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-development", "development")
        self.git(repo, "merge", "--no-ff", "-m", "chore: align main into development", "main")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.assertNotEqual(self.git(repo, "diff", "--name-only", f"{alignment_sha}^1..{alignment_sha}").stdout.strip(), "")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-main-into-development",
            head_sha=alignment_sha,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_main_to_development_alignment_blocks_stale_or_wrong_second_parent(self) -> None:
        repo, development_sha, _, alignment_sha = self.main_development_alignment_repo(
            "main-development-stale-main"
        )
        self.git(repo, "checkout", "-q", "main")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "chore: advance current main")
        self.git(repo, "push", "-q", "origin", "main")
        self.git(repo, "checkout", "-q", alignment_sha)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-main-into-development",
            head_sha=alignment_sha,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

        repo, development_sha, main_sha, _ = self.main_development_alignment_repo(
            "main-development-wrong-second-parent"
        )
        self.git(repo, "checkout", "-q", "-b", "unrelated", main_sha)
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "chore: unrelated equivalent tree")
        self.git(repo, "checkout", "-q", "-B", "chore/align-unrelated-into-development", "development")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: align unrelated into development", "unrelated")
        wrong_parent_alignment = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-unrelated-into-development",
            head_sha=wrong_parent_alignment,
        )
        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_main_to_development_alignment_blocks_unrelated_merge_outside_main_lineage(self) -> None:
        repo, development_sha, main_sha = self.main_development_direct_main_alignment_repo(
            "main-development-unrelated-outside-main-lineage"
        )
        self.git(repo, "checkout", "-q", "-b", "unrelated", main_sha)
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "chore: unrelated side history")
        self.git(repo, "checkout", "-q", "-B", "chore/align-main-plus-unrelated-into-development", main_sha)
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: merge unrelated side history", "unrelated")
        head_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(self.git(repo, "diff", "--name-only", f"{development_sha}..{head_sha}").stdout.strip(), "")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-main-plus-unrelated-into-development",
            head_sha=head_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_main_to_development_alignment_fetch_failure_fails_closed(self) -> None:
        repo, development_sha, _, alignment_sha = self.main_development_alignment_repo(
            "main-development-missing-main-ref"
        )
        engine = load_engine_module()
        self.assertTrue(engine.resolve_fresh_origin_main_tip(repo))
        self.git(repo, "remote", "remove", "origin")

        self.assertEqual(engine.resolve_fresh_origin_main_tip(repo), "")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-main-into-development",
            head_sha=alignment_sha,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_normal_development_pr_still_blocks_accidental_merge_commits(self) -> None:
        repo, base = self.init_repo("normal-development-accidental-merge", profile="framework")
        self.git(repo, "checkout", "-q", "-B", "development", base)
        self.write(repo / "app" / "ExistingDevelopment.php", "<?php\nreturn 'first';\n")
        self.commit(repo, "feat: add development content")
        previous_development = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "feature/history", previous_development)
        self.write(repo / "app" / "MergedFeature.php", "<?php\nreturn 'second';\n")
        self.commit(repo, "feat: add merged feature")
        self.git(repo, "checkout", "-q", "development")
        self.git(repo, "merge", "--no-ff", "-m", "feat: merge historical feature", "feature/history")
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.attach_origin_with_development_and_main(repo, "normal-development-accidental-merge-origin.git")
        self.git(repo, "checkout", "-q", "development")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            previous_development,
            static_only=True,
            base_ref="development",
            head_ref="feature/history",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_normal_development_to_staging_merge_hygiene_still_blocks_contentful_merge(self) -> None:
        repo, base = self.init_repo("normal-development-staging-contentful-merge", profile="framework")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        self.write(repo / "app" / "ExistingDevelopment.php", "<?php\nreturn 'first';\n")
        self.commit(repo, "feat: add first development content")
        self.git(repo, "checkout", "-q", "-b", "feature/history", base)
        self.write(repo / "app" / "MergedFeature.php", "<?php\nreturn 'second';\n")
        self.commit(repo, "feat: add merged feature")
        self.git(repo, "checkout", "-q", "development")
        self.git(repo, "merge", "--no-ff", "-m", "feat: merge historical feature", "feature/history")
        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.attach_origin_with_development_and_staging(repo, "normal-development-staging-contentful-origin.git")
        self.git(repo, "checkout", "-q", "development")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="staging",
            head_ref="development",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "FAIL")
        self.assertIn("Accidental merge commits detected", report)

    def test_first_parent_commit_message_policy_warns_for_new_bad_message(self) -> None:
        repo, base = self.init_repo("bad-first-parent-message", profile="framework")
        self.write(repo / "README.md", "# regression\n\nBad subject.\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "Update README.md")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "WARNING")
        self.assertIn("Commit messages do not match convention", report)

    def test_branch_name_policy_warns_for_bad_branch_name(self) -> None:
        repo, base = self.init_repo("bad-branch-name", profile="framework")
        self.write(repo / "README.md", "# regression\n\nBad branch.\n")
        self.commit(repo, "docs: update readme")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            head_ref="bad_branch_name",
        )

        self.assertEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "WARNING")
        self.assertIn("Branch name `bad_branch_name` does not match allowed convention", report)

    def test_new_secret_content_remains_blocking(self) -> None:
        repo, base = self.init_repo("new-secret-content", profile="framework")
        self.write(repo / "app" / "NewSecret.php", "<?php\n$password = 'new-super-secret-value';\n")
        self.commit(repo, "feat: add secret content")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("High-confidence secret indicators found", report)

    def test_changed_inherited_secret_like_line_remains_blocking(self) -> None:
        repo, base = self.init_repo("changed-inherited-secret-line", profile="framework")
        self.git(repo, "checkout", "-q", "-b", "staging-secret-base", base)
        self.write(repo / "tests" / "Feature" / "InheritedSecretFixtureTest.php", "<?php\n$password = 'old-fixture-secret-value';\n")
        self.commit(repo, "test: add inherited secret-like fixture")
        inherited_base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "feature/change-inherited-secret", inherited_base)
        self.write(repo / "tests" / "Feature" / "InheritedSecretFixtureTest.php", "<?php\n$password = 'changed-fixture-secret-value';\n")
        self.commit(repo, "test: change inherited secret-like fixture")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, inherited_base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("High-confidence secret indicators found", report)

    def test_one_time_branch_alignment_allows_exact_main_tree_plus_caller_overlay(self) -> None:
        repo, development_sha = self.init_repo("branch-alignment-exact-tree")
        self.git(repo, "checkout", "-q", "-b", "main", development_sha)
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", "jobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n")
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n.github/** @SaurabhVermaIN\n")
        self.write(repo / ".env.testing", "APP_ENV=testing\nAPP_KEY=base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\nDB_DATABASE=telepathy_test\n")
        self.write(repo / "app" / "Http" / "Controllers" / "BaselineController.php", "<?php\nclass BaselineController {}\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "legacy import before conventions")
        main_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-development", development_sha)
        self.git(repo, "merge", "--no-ff", "-X", "theirs", "-m", "Merge main baseline into development", main_sha)
        merge_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", "jobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc24\n")
        self.commit(repo, "ci: consume pr qa rc24")
        head_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.branch_alignment_policy_for(
            base_sha=development_sha,
            head_sha=head_sha,
            merge_sha=merge_sha,
            target_sha=main_sha,
        )

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-main-into-development",
            head_sha=head_sha,
            repository="Synergie-ITCI/telemedicine-backend",
            policy_path=policy,
            body_extra=self.branch_alignment_marker(),
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertTrue(report_json["summary"]["baseline_alignment"]["authorized"])

    def test_one_time_branch_alignment_blocks_candidate_tree_drift(self) -> None:
        repo, development_sha = self.init_repo("branch-alignment-tree-drift")
        self.git(repo, "checkout", "-q", "-b", "main", development_sha)
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", "jobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n")
        self.write(repo / "app" / "Http" / "Controllers" / "BaselineController.php", "<?php\nclass BaselineController {}\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "legacy import before conventions")
        main_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-development", development_sha)
        self.git(repo, "merge", "--no-ff", "-X", "theirs", "-m", "Merge main baseline into development", main_sha)
        merge_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", "jobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc24\n")
        self.write(repo / "app" / "Http" / "Controllers" / "BaselineController.php", "<?php\nclass BaselineController { public function drift() {} }\n")
        self.commit(repo, "ci: consume pr qa rc24")
        head_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.branch_alignment_policy_for(
            base_sha=development_sha,
            head_sha=head_sha,
            merge_sha=merge_sha,
            target_sha=main_sha,
        )

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            development_sha,
            static_only=True,
            base_ref="development",
            head_ref="chore/align-main-into-development",
            head_sha=head_sha,
            repository="Synergie-ITCI/telemedicine-backend",
            policy_path=policy,
            body_extra=self.branch_alignment_marker(),
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "FAIL")
        self.assertIn("candidate differs from approved application source outside the governance overlay", report)

    def test_sql_migration_is_classified_by_sql_adapter(self) -> None:
        repo, base = self.init_repo("sql-migration")
        self.write(
            repo / "migrations" / "001_identity.sql",
            "create table user_identities (id uuid primary key, normalized_email text not null unique);\n",
        )
        self.commit(repo, "feat: add identity migration")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Executable Classification"], "PASS")
        self.assertTrue(any(result.get("technology") == "SQL/PostgreSQL" for result in report_json["results"]))

    def test_large_normal_feature_pr_exceeds_size_thresholds(self) -> None:
        repo, base = self.init_repo("large-normal-feature")
        for index in range(205):
            self.write(repo / "docs" / f"note-{index:03d}.md", ("ordinary docs change\n" * 30))
        self.commit(repo, "docs: add large feature fixture")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")
        self.assertIn("PR exceeds central size thresholds", report)

    def test_generated_npm_lockfile_bulk_does_not_fail_additions_threshold(self) -> None:
        repo, base = self.init_repo("npm-lockfile-bulk")
        self.write(repo / "package.json", json.dumps({"scripts": {"production": "echo build"}, "dependencies": {}}))
        self.write(repo / "package-lock.json", self.large_package_lock())
        self.commit(repo, "fix: add reproducible npm lockfile")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertNotEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")
        self.assertGreater(report_json["summary"]["raw_additions"], 5000)
        self.assertGreater(report_json["summary"]["generated_lockfile_additions_excluded"], 5000)
        self.assertLess(report_json["summary"]["effective_additions"], 5000)
        risk_result = next(result for result in report_json["results"] if result["gate"] == "Risk Engine")
        self.assertIn("RAW_ADDITIONS", "\n".join(risk_result["details"]))
        self.assertIn("EFFECTIVE_ADDITIONS", "\n".join(risk_result["details"]))

    def test_governed_staging_to_main_bulk_promotion_uses_direct_size_for_thresholds(self) -> None:
        repo, base = self.init_repo("governed-promotion-bulk-size")
        self.git(repo, "checkout", "-q", "-B", "development", base)
        for index in range(240):
            self.write(repo / "docs" / f"history-{index:03d}.md", "already governed promotion content\n" * 30)
        self.commit(repo, "docs: add governed source bulk")
        development_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-B", "main", base)
        for index in range(240):
            self.write(repo / "docs" / f"history-{index:03d}.md", "already governed promotion content\n" * 30)
        self.commit(repo, "docs: promote equivalent governed source bulk")
        current_main = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "update-ref", "refs/remotes/origin/main", current_main)
        self.assertEqual(
            self.git(repo, "rev-parse", f"{development_sha}^{{tree}}").stdout.strip(),
            self.git(repo, "rev-parse", f"{current_main}^{{tree}}").stdout.strip(),
        )

        self.git(repo, "checkout", "-q", "-B", "staging", base)
        self.git(repo, "merge", "--no-ff", "-m", "Merge pull request #99 from Synergie-ITCI/development", "development")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            current_main,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertNotEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")
        risk_result = next(result for result in report_json["results"] if result["gate"] == "Risk Engine")
        details = "\n".join(risk_result["details"])
        self.assertIn("PROMOTION_DIRECT_CHANGED_FILES: 0", details)
        self.assertIn("PROMOTION_DIRECT_EFFECTIVE_ADDITIONS: 0", details)

    def test_direct_oversized_staging_to_main_content_still_fails_size_thresholds(self) -> None:
        repo, base = self.init_repo("direct-promotion-oversized-size")
        self.git(repo, "checkout", "-q", "-B", "staging", base)
        for index in range(205):
            self.write(repo / "docs" / f"direct-{index:03d}.md", "direct staging content\n" * 30)
        self.commit(repo, "docs: add direct oversized staging content")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")
        self.assertIn("PR exceeds central size thresholds", report)

    def test_tree_equivalent_promoted_staging_history_is_not_recounted(self) -> None:
        repo, base = self.init_repo("promotion-tree-equivalent-checkpoint")
        self.git(repo, "checkout", "-q", "-B", "staging", base)
        for index in range(188):
            self.write(repo / "docs" / f"promoted-{index:03d}.md", "previously reviewed content\n" * 30)
        self.commit(repo, "docs: add prior staging promotion")
        prior_staging = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-B", "main", base)
        for index in range(188):
            self.write(repo / "docs" / f"promoted-{index:03d}.md", "previously reviewed content\n" * 30)
        self.commit(repo, "docs: promote equivalent prior staging tree")
        current_main = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "update-ref", "refs/remotes/origin/main", current_main)
        self.assertEqual(
            self.git(repo, "rev-parse", f"{prior_staging}^{{tree}}").stdout.strip(),
            self.git(repo, "rev-parse", f"{current_main}^{{tree}}").stdout.strip(),
        )

        self.git(repo, "checkout", "-q", "staging")
        self.write(repo / "docs" / "new-promotion.md", "new reviewed content\n" * 107)
        self.commit(repo, "docs: add current staging promotion delta")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            current_main,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertNotEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")
        risk_result = next(result for result in report_json["results"] if result["gate"] == "Risk Engine")
        details = "\n".join(risk_result["details"])
        self.assertIn("PROMOTION_DIRECT_EFFECTIVE_ADDITIONS: 107", details)
        self.assertIn("PROMOTION_CURRENT_NET_EFFECTIVE_ADDITIONS: 107", details)
        self.assertIn("PROMOTION_DIRECT_TREE_EQUIVALENT_CHECKPOINT_APPLIED: 1", details)

    def test_large_reverted_changes_after_tree_checkpoint_still_fail(self) -> None:
        repo, base = self.init_repo("promotion-post-checkpoint-reverted")
        self.git(repo, "checkout", "-q", "-B", "staging", base)
        self.write(repo / "docs" / "promoted.md", "already promoted\n")
        self.commit(repo, "docs: add prior staging promotion")

        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "docs" / "promoted.md", "already promoted\n")
        self.commit(repo, "docs: promote equivalent prior staging tree")
        current_main = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "update-ref", "refs/remotes/origin/main", current_main)

        self.git(repo, "checkout", "-q", "staging")
        self.write(repo / "docs" / "transient.md", "transient promotion content\n" * 5100)
        self.commit(repo, "docs: add oversized transient promotion content")
        (repo / "docs" / "transient.md").unlink()
        self.commit(repo, "docs: revert oversized transient promotion content")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            current_main,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")

    def test_reintroducing_old_main_tree_is_caught_by_net_diff(self) -> None:
        repo, base = self.init_repo("promotion-old-main-tree-net-diff")
        self.git(repo, "checkout", "-q", "-B", "main", base)
        for index in range(188):
            self.write(repo / "docs" / f"legacy-{index:03d}.md", "legacy main content\n" * 30)
        self.commit(repo, "docs: add old main bulk tree")
        old_main = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        for index in range(188):
            (repo / "docs" / f"legacy-{index:03d}.md").unlink()
        self.commit(repo, "docs: remove old main bulk tree")
        current_main = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "update-ref", "refs/remotes/origin/main", current_main)

        self.git(repo, "checkout", "-q", "-B", "staging", base)
        for index in range(188):
            self.write(repo / "docs" / f"legacy-{index:03d}.md", "legacy main content\n" * 30)
        self.commit(repo, "docs: reintroduce old main tree")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(
            self.git(repo, "rev-parse", f"{old_main}^{{tree}}").stdout.strip(),
            self.git(repo, "rev-parse", f"{staging_sha}^{{tree}}").stdout.strip(),
        )

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            current_main,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")

    def test_missing_tree_checkpoint_retains_cumulative_direct_behavior(self) -> None:
        repo, base = self.init_repo("promotion-missing-tree-checkpoint")
        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "docs" / "main-only.md", "main reviewed content\n")
        self.commit(repo, "chore: keep main current")
        current_main = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "update-ref", "refs/remotes/origin/main", current_main)

        self.git(repo, "checkout", "-q", "-B", "staging", base)
        for index in range(188):
            self.write(repo / "docs" / f"unpromoted-{index:03d}.md", "unpromoted staging content\n" * 30)
        self.commit(repo, "docs: add unpromoted staging bulk")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            current_main,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")

    def test_false_tree_equivalence_cannot_advance_promotion_checkpoint(self) -> None:
        repo, base = self.init_repo("promotion-false-tree-equivalence")
        self.git(repo, "checkout", "-q", "-B", "main", base)
        for index in range(188):
            self.write(repo / "docs" / f"near-{index:03d}.md", "reviewed content\n" * 30)
        self.commit(repo, "docs: add near-equivalent main tree")
        current_main = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "update-ref", "refs/remotes/origin/main", current_main)

        self.git(repo, "checkout", "-q", "-B", "staging", base)
        for index in range(188):
            text = "reviewed content\n" * 30
            if index == 187:
                text += "staging-only difference\n"
            self.write(repo / "docs" / f"near-{index:03d}.md", text)
        self.commit(repo, "docs: add non-equivalent staging tree")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            current_main,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")

    def test_authored_source_bulk_still_fails_with_generated_npm_lockfile(self) -> None:
        repo, base = self.init_repo("npm-lockfile-plus-source-bulk")
        self.write(repo / "package.json", json.dumps({"scripts": {"production": "echo build"}, "dependencies": {}}))
        self.write(repo / "package-lock.json", self.large_package_lock())
        self.write(repo / "src" / "bulk.js", "console.log('line');\n" * 6000)
        self.commit(repo, "feat: add oversized authored source")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")
        self.assertIn("EFFECTIVE_ADDITIONS", report)

    def test_large_arbitrary_json_counts_normally_for_risk_size(self) -> None:
        repo, base = self.init_repo("arbitrary-json-bulk")
        self.write(repo / "data" / "bulk.json", "{\n" + "\n".join(f'  \"k{index}\": {index},' for index in range(10000)) + "\n  \"done\": true\n}\n")
        self.commit(repo, "feat: add large json fixture")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["generated_lockfile_additions_excluded"], 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")
        self.assertIn("EFFECTIVE_ADDITIONS", report)

    def test_package_lock_without_package_json_counts_normally_for_risk_size(self) -> None:
        repo, base = self.init_repo("lockfile-without-package-json")
        self.write(repo / "package-lock.json", self.large_package_lock())
        self.commit(repo, "chore: add orphan npm lockfile")

        code, _, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["generated_lockfile_additions_excluded"], 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")

    def test_malformed_package_lock_counts_normally_for_risk_size(self) -> None:
        repo, base = self.init_repo("malformed-lockfile")
        self.write(repo / "package.json", json.dumps({"dependencies": {}}))
        self.write(repo / "package-lock.json", "{\n" + ("not json\n" * 10000))
        self.commit(repo, "chore: add malformed npm lockfile")

        code, _, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["generated_lockfile_additions_excluded"], 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")

    def test_valid_npm_lockfile_remains_in_changed_file_count(self) -> None:
        repo, base = self.init_repo("lockfile-changed-file-count")
        self.write(repo / "package.json", json.dumps({"dependencies": {}}))
        self.write(repo / "package-lock.json", self.large_package_lock())
        self.commit(repo, "fix: add npm package metadata")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["changed_files"], 2)
        self.assertGreater(report_json["summary"]["generated_lockfile_additions_excluded"], 0)

    def test_npm_lockfile_version_three_is_excluded_from_risk_size(self) -> None:
        repo, base = self.init_repo("lockfile-version-three")
        self.write(repo / "package.json", json.dumps({"dependencies": {}}))
        self.write(repo / "package-lock.json", self.large_package_lock(lockfile_version=3))
        self.commit(repo, "fix: add npm lockfile")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            extra_args=["--no-command-runs"],
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertGreater(report_json["summary"]["generated_lockfile_additions_excluded"], 0)

    def test_invalid_npm_lockfile_versions_are_not_excluded_from_risk_size(self) -> None:
        cases = [
            ("zero", 0),
            ("float", 1.5),
            ("string", "3"),
            ("unknown", 999),
        ]
        for name, version in cases:
            with self.subTest(name=name):
                repo, base = self.init_repo(f"lockfile-version-{name}")
                self.write(repo / "package.json", json.dumps({"dependencies": {}}))
                self.write(repo / "package-lock.json", self.large_package_lock(lockfile_version=version))
                self.commit(repo, "fix: add npm lockfile")

                code, _, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    base,
                    extra_args=["--no-command-runs"],
                    review_policy={"mergeable": True, "reviews": []},
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["generated_lockfile_additions_excluded"], 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Risk Engine"], "FAIL")

    def test_generated_npm_lockfile_does_not_bypass_dependency_gate(self) -> None:
        npm_log = self.tmp / "npm-lockfile-risk.log"
        fake_npm = self.bin / "npm"
        fake_npm.write_text(
            f"""#!/usr/bin/env bash
printf '%s\\n' "$*" >> {npm_log}
if [ "$1" = "audit" ]; then
  printf '{{"metadata":{{"vulnerabilities":{{"high":0,"critical":0}}}}}}\\n'
fi
exit 0
""",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)
        repo, base = self.init_repo("lockfile-dependency-gate")
        self.write(repo / "package.json", json.dumps({"scripts": {"production": "echo build"}, "dependencies": {}}))
        self.write(repo / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.commit(repo, "fix: add npm lockfile")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        npm_commands = npm_log.read_text(encoding="utf-8")
        self.assertIn("ci", npm_commands)
        self.assertIn("audit --audit-level=high --json", npm_commands)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Dependencies"], "PASS")

    def test_canonical_development_to_staging_branch_name_is_allowed(self) -> None:
        repo, base = self.init_repo("canonical-development-to-staging")
        self.write(repo / "README.md", "# canonical promotion\n")
        self.commit(repo, "docs: update promotion fixture")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="staging",
            head_ref="development",
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")

    def init_programme_platform_baseline_repo(self, name: str, *, include_secret: bool = False) -> tuple[Path, str, str]:
        fake_pip_audit = self.bin / "pip-audit"
        fake_pip_audit.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        fake_pip_audit.chmod(0o755)
        repo = self.tmp / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "qa@example.invalid")
        self.git(repo, "config", "user.name", "QA Regression")
        self.write(
            repo / ".github" / "pr-qa.yml",
            self.base_config()
            + "branch_naming:\n"
            + "  allowed_patterns:\n"
            + "    - '^(feature|fix|hotfix|release|chore|docs|test|refactor|security|codex)/[a-zA-Z0-9._/-]+$'\n",
        )
        self.write(repo / "README.md", "# staging shell\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: staging shell")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "development")
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n.github/** @SaurabhVermaIN\n")
        self.write(repo / ".github" / "pull_request_template.md", "## Business Purpose\n\n## Testing Performed\n\n## Rollback Strategy\n\n## Linked Issue\n")
        self.write(repo / ".github" / "workflows" / "architecture-governance.yml", "name: architecture\non: pull_request\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo ok\n")
        self.write(repo / "apps" / "api" / "alembic" / "versions" / "20260815_0016_sign_authenticated_database_context.py", "revision = '20260815_0016'\ndown_revision = '20260815_0015'\n")
        for index in range(205):
            self.write(repo / "docs" / f"baseline-{index:03d}.md", ("verified baseline evidence\n" * 30))
        if include_secret:
            self.write(repo / "apps" / "api" / "app" / "secret_fixture.py", "password = 'real-secret-password-value'\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "Merge pull request #13 from feature/p1a-config-driven-case-lifecycle")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        return repo, base, head

    def test_programme_platform_one_time_baseline_allows_only_exact_verified_development_to_staging(self) -> None:
        repo, base, head = self.init_programme_platform_baseline_repo("programme-platform-baseline")
        policy = self.programme_platform_policy_for(base_sha=base, head_sha=head)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="staging",
            head_ref="development",
            head_sha=head,
            repository="Synergie-ITCI/programme-management-platform",
            baseline_alignment=True,
            body_extra=self.programme_platform_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "PASS")
        self.assertIn(report_json["summary"]["gate_statuses"]["Risk Engine"], {"PASS", "WARNING"})
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertIn("Inherited baseline protected resources match the exact approved source", report)
        self.assertNotIn("PR exceeds central size thresholds", report)

    def test_programme_platform_one_time_baseline_rejects_wrong_scope_or_reuse(self) -> None:
        repo, base, head = self.init_programme_platform_baseline_repo("programme-platform-baseline-scope")
        policy = self.programme_platform_policy_for(base_sha=base, head_sha=head)
        cases = [
            {
                "name": "another repository",
                "repository": "Synergie-ITCI/another-repo",
                "base_ref": "staging",
                "head_ref": "development",
                "head_sha": head,
                "base": base,
                "needle": "is not authorized",
            },
            {
                "name": "another development sha",
                "repository": "Synergie-ITCI/programme-management-platform",
                "base_ref": "staging",
                "head_ref": "development",
                "head_sha": base,
                "base": base,
                "needle": "source SHA",
            },
            {
                "name": "another source branch",
                "repository": "Synergie-ITCI/programme-management-platform",
                "base_ref": "staging",
                "head_ref": "release/programme-platform-baseline",
                "head_sha": head,
                "base": base,
                "needle": "source branch",
            },
            {
                "name": "another target branch",
                "repository": "Synergie-ITCI/programme-management-platform",
                "base_ref": "main",
                "head_ref": "development",
                "head_sha": head,
                "base": base,
                "needle": "target branch",
            },
            {
                "name": "reuse after staging moved",
                "repository": "Synergie-ITCI/programme-management-platform",
                "base_ref": "staging",
                "head_ref": "development",
                "head_sha": head,
                "base": head,
                "needle": "destination SHA",
            },
        ]
        for case in cases:
            with self.subTest(case=case["name"]):
                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    case["base"],
                    static_only=True,
                    base_ref=case["base_ref"],
                    head_ref=case["head_ref"],
                    head_sha=case["head_sha"],
                    repository=case["repository"],
                    baseline_alignment=True,
                    body_extra=self.programme_platform_marker(),
                    policy_path=policy,
                    review_policy={"mergeable": True, "reviews": []},
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "FAIL")
                self.assertIn(case["needle"], report)

    def test_programme_platform_one_time_baseline_does_not_waive_evidence_or_secrets(self) -> None:
        repo, base, head = self.init_programme_platform_baseline_repo("programme-platform-baseline-evidence")
        policy = self.programme_platform_policy_for(base_sha=base, head_sha=head)

        missing_evidence_code, missing_evidence_report, missing_evidence_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="staging",
            head_ref="development",
            head_sha=head,
            repository="Synergie-ITCI/programme-management-platform",
            baseline_alignment=True,
            body_override=self.programme_platform_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(missing_evidence_code, 0)
        self.assertEqual(missing_evidence_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(missing_evidence_json["summary"]["gate_statuses"]["Evidence"], "WARNING")
        self.assertIn("Administrative PR template evidence is missing", missing_evidence_report)

        repo, base, head = self.init_programme_platform_baseline_repo("programme-platform-baseline-secret", include_secret=True)
        policy = self.programme_platform_policy_for(base_sha=base, head_sha=head)
        secret_code, secret_report, secret_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="staging",
            head_ref="development",
            head_sha=head,
            repository="Synergie-ITCI/programme-management-platform",
            baseline_alignment=True,
            body_extra=self.programme_platform_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(secret_code, 0)
        self.assertEqual(secret_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(secret_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("High-confidence secret indicators found", secret_report)

    def test_authorized_telemedicine_baseline_relaxes_size_history_and_safe_fixtures(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base = self.init_repo("telemedicine-authorized-baseline")
        self.write(repo / "composer.json", json.dumps({"require": {}, "scripts": {"test": "echo ok"}}))
        self.write(repo / "composer.lock", json.dumps({"packages": [], "packages-dev": []}))
        self.write(repo / ".env.testing", "APP_ENV=testing\nAPP_KEY=base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\n")
        self.write(repo / "baseline.docx", "baseline binary fixture\x00\n")
        for index in range(205):
            self.write(repo / "docs" / f"baseline-{index:03d}.md", ("baseline docs change\n" * 30))
        self.write(repo / "database" / "migrations" / "2026_08_12_000001_create_baseline_table.php", "<?php\nreturn new class { public function up() { Schema::create('baseline', function ($table) {}); } public function down() { Schema::dropIfExists('baseline'); } };\n")
        self.commit(repo, "legacy baseline import")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=head, minimum_changed_files=200)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Integrity"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Migration Risk"], "WARNING")
        self.assertIn("BASELINE ALIGNMENT PREFLIGHT", report)
        self.assertIn("Baseline-only repository integrity relaxations applied", report)
        self.assertNotIn("PR exceeds central size thresholds", report)

    def test_authorized_telemedicine_source_overlay_accepts_exact_governance_overlay(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_telemedicine_overlay_repo()
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_overlay_policy_for(base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertTrue(report_json["summary"]["baseline_alignment"]["authorized"])
        self.assertIn("BASELINE ALIGNMENT PREFLIGHT", report)

    def test_authorized_telemedicine_baseline_classifies_inherited_content_findings(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        base_policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Integrity"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Git Validation"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
        self.assertIn("INHERITED_BASELINE", report)
        self.assertIn("AUTHORIZED_OVERLAY", report)
        self.assertIn("Inherited baseline deployment-sensitive content requires human review", report)

    def test_authorized_telemedicine_baseline_marker_activates_inherited_classification(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        base_policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=False,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertTrue(report_json["summary"]["baseline_alignment"]["requested"])
        self.assertTrue(report_json["summary"]["baseline_alignment"]["authorized"])
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Integrity"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Hygiene"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Git Validation"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
        self.assertIn("INHERITED_BASELINE", report)

    def test_source_overlay_authorizes_main_ancestry_candidate_by_final_tree(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        self.git(repo, "checkout", "-q", "-B", "release/production-baseline-alignment-20260812", base)
        self.git(repo, "rm", "-qr", ".")
        completed = subprocess.run(
            ["git", "checkout", source, "--", "."],
            cwd=repo,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n",
        )
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: rebuild baseline candidate on main ancestry")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        base_policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=False,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertTrue(report_json["summary"]["baseline_alignment"]["authorized"])
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")

    def test_source_overlay_accepts_inherited_gitleaks_fingerprint_commit_drift(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        secret_path = "tests/Feature/InheritedGitleaksFixtureTest.php"
        self.git(repo, "checkout", "-q", "staging-source")
        self.write(repo / secret_path, "<?php\nconst TOKEN_FIXTURE = 'test-fixture-token-value';\n")
        self.git(repo, "add", secret_path)
        self.git(repo, "commit", "-q", "-m", "test: add inherited gitleaks fixture")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "release/production-baseline-alignment-20260812", base)
        self.git(repo, "rm", "-qr", ".")
        completed = subprocess.run(["git", "checkout", source, "--", "."], cwd=repo, text=True, capture_output=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n",
        )
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: rebuild baseline candidate on main ancestry")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.install_fake_gitleaks_report(
            [
                {
                    "RuleID": "generic-api-key",
                    "File": secret_path,
                    "StartLine": 2,
                    "Fingerprint": f"{head}:{secret_path}:generic-api-key:2",
                }
            ]
        )
        base_policy = self.baseline_policy_for(
            base_sha=base,
            head_sha=source,
            minimum_changed_files=1,
            gitleaks_allowlist=[
                {
                    "rule_id": "generic-api-key",
                    "path": secret_path,
                    "line": 2,
                    "fingerprint": f"{source}:{secret_path}:generic-api-key:2",
                    "expires_after": "2099-12-31T23:59:59Z",
                }
            ],
        )
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=False,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING")
        self.assertIn("Gitleaks executed and returned only centrally allowlisted baseline fixture fingerprints", report)

    def test_source_overlay_rejects_new_gitleaks_fingerprint_despite_commit_drift_logic(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        self.write(repo / "tests" / "Feature" / "NewSecretFixtureTest.php", "<?php\nconst TOKEN_FIXTURE = 'new-secret-token-value';\n")
        self.commit(repo, "test: add non inherited gitleaks fixture")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.install_fake_gitleaks_report(
            [
                {
                    "RuleID": "generic-api-key",
                    "File": "tests/Feature/NewSecretFixtureTest.php",
                    "StartLine": 2,
                    "Fingerprint": f"{head}:tests/Feature/NewSecretFixtureTest.php:generic-api-key:2",
                }
            ]
        )
        base_policy = self.baseline_policy_for(
            base_sha=base,
            head_sha=source,
            minimum_changed_files=1,
            gitleaks_allowlist=[
                {
                    "rule_id": "generic-api-key",
                    "path": "tests/Feature/NewSecretFixtureTest.php",
                    "line": 2,
                    "fingerprint": f"{source}:tests/Feature/NewSecretFixtureTest.php:generic-api-key:2",
                    "expires_after": "2099-12-31T23:59:59Z",
                }
            ],
        )
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=False,
            body_extra=self.baseline_marker(),
            policy_path=policy,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("Gitleaks detected secrets", report)

    def test_source_overlay_accepts_inherited_gitleaks_stale_line_coordinates_for_fixture_shape(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        secret_path = "tests/Feature/InheritedGitleaksFixtureTest.php"
        self.git(repo, "checkout", "-q", "staging-source")
        self.write(
            repo / secret_path,
            "<?php\n// harmless test fixture padding\nconfig(['jwt.secret' => 'baseline-fixture-test-secret']);\n",
        )
        self.git(repo, "add", secret_path)
        self.git(repo, "commit", "-q", "-m", "test: add inherited stale-coordinate gitleaks fixture")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "release/production-baseline-alignment-20260812", base)
        self.git(repo, "rm", "-qr", ".")
        completed = subprocess.run(["git", "checkout", source, "--", "."], cwd=repo, text=True, capture_output=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n",
        )
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: rebuild baseline candidate on main ancestry")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.install_fake_gitleaks_report(
            [
                {
                    "RuleID": "generic-api-key",
                    "File": secret_path,
                    "StartLine": 3,
                    "Fingerprint": f"{head}:{secret_path}:generic-api-key:3",
                }
            ]
        )
        base_policy = self.baseline_policy_for(
            base_sha=base,
            head_sha=source,
            minimum_changed_files=1,
            gitleaks_allowlist=[
                {
                    "rule_id": "generic-api-key",
                    "path": secret_path,
                    "line": 2,
                    "fingerprint": f"{source}:{secret_path}:generic-api-key:2",
                    "expires_after": "2099-12-31T23:59:59Z",
                }
            ],
        )
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=False,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING")
        self.assertIn("Gitleaks executed and returned only centrally allowlisted baseline fixture fingerprints", report)

    def test_source_overlay_rejects_inherited_gitleaks_real_token_shape(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        secret_path = "tests/Feature/InheritedRealTokenShapeTest.php"
        self.git(repo, "checkout", "-q", "staging-source")
        self.write(repo / secret_path, "<?php\nconst TOKEN = 'ghp_abcdefghijklmnopqrstuvwxyz123456';\n")
        self.git(repo, "add", secret_path)
        self.git(repo, "commit", "-q", "-m", "test: add inherited real token-shaped fixture")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "release/production-baseline-alignment-20260812", base)
        self.git(repo, "rm", "-qr", ".")
        completed = subprocess.run(["git", "checkout", source, "--", "."], cwd=repo, text=True, capture_output=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n",
        )
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: rebuild baseline candidate on main ancestry")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.install_fake_gitleaks_report(
            [
                {
                    "RuleID": "generic-api-key",
                    "File": secret_path,
                    "StartLine": 2,
                    "Fingerprint": f"{head}:{secret_path}:generic-api-key:2",
                }
            ]
        )
        base_policy = self.baseline_policy_for(
            base_sha=base,
            head_sha=source,
            minimum_changed_files=1,
            gitleaks_allowlist=[
                {
                    "rule_id": "generic-api-key",
                    "path": secret_path,
                    "line": 1,
                    "fingerprint": f"{source}:{secret_path}:generic-api-key:1",
                    "expires_after": "2099-12-31T23:59:59Z",
                }
            ],
        )
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=False,
            body_extra=self.baseline_marker(),
            policy_path=policy,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("Gitleaks detected secrets", report)

    def test_source_overlay_accepts_inherited_config_reference_fallback_secret(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        fixture_path = "app/Services/Security/SmsGatewayService.php"
        self.git(repo, "checkout", "-q", "staging-source")
        self.write(
            repo / fixture_path,
            "<?php\n$this->line('Reference password: '.$result['admin']['password']);\n",
        )
        self.git(repo, "add", fixture_path)
        self.git(repo, "commit", "-q", "-m", "test: add inherited config-reference fixture")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "release/production-baseline-alignment-20260812", base)
        self.git(repo, "rm", "-qr", ".")
        completed = subprocess.run(["git", "checkout", source, "--", "."], cwd=repo, text=True, capture_output=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n",
        )
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: rebuild baseline candidate on main ancestry")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        base_policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=False,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING")
        self.assertIn("Inherited baseline secret-like false positives were classified", report)
        self.assertIn("app/Services/Security/SmsGatewayService.php: generic credential assignment", report)

    def test_source_overlay_rejects_inherited_literal_fallback_secret_without_exact_allowance(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_inherited_content_repo()
        fixture_path = "app/Services/Security/SmsGatewayService.php"
        self.git(repo, "checkout", "-q", "staging-source")
        self.write(repo / fixture_path, "<?php\n$password = 'literal-production-secret';\n")
        self.git(repo, "add", fixture_path)
        self.git(repo, "commit", "-q", "-m", "test: add inherited literal secret fixture")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-B", "release/production-baseline-alignment-20260812", base)
        self.git(repo, "rm", "-qr", ".")
        completed = subprocess.run(["git", "checkout", source, "--", "."], cwd=repo, text=True, capture_output=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non:\n  pull_request:\n    types: [opened, synchronize, reopened, ready_for_review, edited]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc13\n",
        )
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: rebuild baseline candidate on main ancestry")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        base_policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=False,
            body_extra=self.baseline_marker(),
            policy_path=policy,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("generic credential assignment", report)

    def test_authorized_telemedicine_baseline_blocks_new_non_inherited_findings(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        cases = [
            ("app/NewWhitespace.php", "<?php\nclass NewWhitespace {    \n}\n", "Git Validation", "trailing whitespace"),
            ("app/NewConflict.php", "<?php\n<<<<<<< HEAD\n", "Repository Hygiene", "Merge conflict markers found"),
            (".env.testing.example", "APP_ENV=testing\nAPP_KEY=base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=\nDB_PASSWORD=live-password\nHEALTH_WORKER_GOOGLE_ROUTES_API_KEY=\n", "Baseline Alignment", "candidate differs from approved application source outside the governance overlay"),
            ("public/assest/plugins/codemirror/mode/factor/factor.js", "const token = \"new-static-change-not-in-source\";\n", "Baseline Alignment", "candidate differs from approved application source outside the governance overlay"),
            (".github/workflows/new-deploy.yml", "name: new deploy\non: workflow_dispatch\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo production\n", "Baseline Alignment", "candidate differs from approved application source outside the governance overlay"),
            ("database/migrations/2026_08_12_000099_tamper.php", "<?php\nreturn new class { public function up() { Schema::dropIfExists('users'); } };\n", "Baseline Alignment", "candidate differs from approved application source outside the governance overlay"),
            ("composer.lock", json.dumps({"packages": [{"name": "unexpected/package", "version": "1.0.0"}]}), "Baseline Alignment", "candidate differs from approved application source outside the governance overlay"),
            ("docs/unexpected.md", "unexpected docs\n", "Baseline Alignment", "candidate differs from approved application source outside the governance overlay"),
        ]
        for path, content, expected_gate, needle in cases:
            with self.subTest(path=path):
                repo, base, source = self.init_inherited_content_repo(f"inherited-new-finding-{abs(hash(path))}")
                self.write(repo / path, content)
                self.commit(repo, "chore: introduce non inherited finding")
                head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
                base_policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
                policy = self.source_overlay_policy_from_base(base_policy=base_policy, base_sha=base, source_sha=source)

                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    base,
                    base_ref="main",
                    head_ref="release/production-baseline-alignment-20260812",
                    head_sha=head,
                    repository="Synergie-ITCI/telemedicine-backend",
                    baseline_alignment=True,
                    body_extra=self.baseline_marker(),
                    policy_path=policy,
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"][expected_gate], "FAIL")
                self.assertIn(needle, report)

    def test_telemedicine_source_overlay_rejects_tamper_cases(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        cases = [
            ("app/Demo.php", "<?php\nclass Tampered {}\n", "candidate differs from approved application source outside the governance overlay"),
            ("routes/api.php", "<?php\nRoute::get('/tampered', fn () => 'bad');\n", "candidate differs from approved application source outside the governance overlay"),
            ("config/app.php", "<?php\nreturn ['debug' => true];\n", "candidate differs from approved application source outside the governance overlay"),
            ("database/migrations/2026_08_12_000002_tamper.php", "<?php\nreturn new class {};\n", "candidate differs from approved application source outside the governance overlay"),
            ("composer.json", json.dumps({"require": {"evil/package": "*"}}), "candidate differs from approved application source outside the governance overlay"),
            (".env.testing", "APP_ENV=testing\nDB_PASSWORD=real-password\n", "candidate differs from approved application source outside the governance overlay"),
            (".github/workflows/deploy.yml", "name: deploy\non: push\njobs: {}\n", "candidate differs from approved application source outside the governance overlay"),
            (".github/workflows/uat-operations.yml", "name: uat\non: workflow_dispatch\njobs: {}\n", "candidate differs from approved application source outside the governance overlay"),
            ("docs/extra.md", "extra\n", "candidate differs from approved application source outside the governance overlay"),
        ]
        for path, content, needle in cases:
            with self.subTest(path=path):
                repo, base, source = self.init_telemedicine_overlay_repo(f"telemedicine-tamper-{len(path)}-{abs(hash(path))}")
                self.write(repo / path, content)
                self.commit(repo, "chore: tamper with baseline candidate")
                head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
                policy = self.baseline_overlay_policy_for(base_sha=base, source_sha=source)

                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    base,
                    base_ref="main",
                    head_ref="release/production-baseline-alignment-20260812",
                    head_sha=head,
                    repository="Synergie-ITCI/telemedicine-backend",
                    baseline_alignment=True,
                    body_extra=self.baseline_marker(),
                    policy_path=policy,
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "FAIL")
                self.assertIn(needle, report)

    def test_telemedicine_source_overlay_rejects_governance_content_tamper(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        cases = [
            (".github/CODEOWNERS", "* @attacker\n", "does not match authorized base content"),
            (".github/actionlint.yaml", "config-variables: {}\n", "does not match authorized base content"),
            (
                ".github/workflows/pr-qa.yml",
                "name: PR Quality Assurance\non: [pull_request]\njobs:\n  pr-qa:\n    permissions: write-all\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@main\n",
                "must only update PR-QA caller",
            ),
        ]
        for path, content, needle in cases:
            with self.subTest(path=path):
                repo, base, source = self.init_telemedicine_overlay_repo(f"telemedicine-governance-tamper-{len(path)}-{abs(hash(path))}")
                self.write(repo / path, content)
                self.commit(repo, "chore: tamper with governance overlay")
                head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
                policy = self.baseline_overlay_policy_for(base_sha=base, source_sha=source)

                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    base,
                    base_ref="main",
                    head_ref="release/production-baseline-alignment-20260812",
                    head_sha=head,
                    repository="Synergie-ITCI/telemedicine-backend",
                    baseline_alignment=True,
                    body_extra=self.baseline_marker(),
                    policy_path=policy,
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "FAIL")
                self.assertIn(needle, report)

    def test_telemedicine_source_overlay_fails_closed_for_wrong_coordinates_marker_and_expiry(self) -> None:
        self.install_fake_composer(audit_exit=0, test_exit=0)
        repo, base, source = self.init_telemedicine_overlay_repo()
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        good_policy = self.baseline_overlay_policy_for(base_sha=base, source_sha=source)
        wrong_source_policy = self.baseline_overlay_policy_for(base_sha=base, source_sha=base)
        expired_policy = self.baseline_overlay_policy_for(base_sha=base, source_sha=source, expires_after="2000-01-01T00:00:00Z")
        cases = [
            {"repository": "Synergie-ITCI/other", "base_ref": "main", "head_ref": "release/production-baseline-alignment-20260812", "body": self.baseline_marker(), "policy": good_policy, "needle": "repository `Synergie-ITCI/other` is not authorized"},
            {"repository": "Synergie-ITCI/telemedicine-backend", "base_ref": "staging", "head_ref": "release/production-baseline-alignment-20260812", "body": self.baseline_marker(), "policy": good_policy, "needle": "target branch `staging` is not authorized"},
            {"repository": "Synergie-ITCI/telemedicine-backend", "base_ref": "main", "head_ref": "release/other", "body": self.baseline_marker(), "policy": good_policy, "needle": "source branch `release/other` is not authorized"},
            {"repository": "Synergie-ITCI/telemedicine-backend", "base_ref": "main", "head_ref": "release/production-baseline-alignment-20260812", "body": "", "policy": good_policy, "needle": "PR body is missing required baseline marker"},
            {"repository": "Synergie-ITCI/telemedicine-backend", "base_ref": "main", "head_ref": "release/production-baseline-alignment-20260812", "body": self.baseline_marker(), "policy": expired_policy, "needle": "baseline authorization expired"},
            {"repository": "Synergie-ITCI/telemedicine-backend", "base_ref": "main", "head_ref": "release/production-baseline-alignment-20260812", "body": self.baseline_marker(), "policy": wrong_source_policy, "needle": "candidate differs from approved application source outside the governance overlay"},
        ]
        for case in cases:
            with self.subTest(needle=case["needle"]):
                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    base,
                    base_ref=case["base_ref"],
                    head_ref=case["head_ref"],
                    head_sha=head,
                    repository=case["repository"],
                    baseline_alignment=True,
                    body_extra=case["body"],
                    policy_path=case["policy"],
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "FAIL")
                self.assertIn(case["needle"], report)

    def test_authorized_baseline_with_real_secret_still_fails(self) -> None:
        repo, base = self.init_repo("baseline-real-secret")
        self.write(repo / ".env", "PASSWORD=\"super-secret-value\"\n")
        for index in range(3):
            self.write(repo / "docs" / f"baseline-{index}.md", "baseline docs change\n")
        self.commit(repo, "legacy baseline import")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=head, minimum_changed_files=1)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("environment file committed", report)
        self.assertIn("generic credential assignment", report)

    def test_authorized_baseline_with_composer_advisory_still_fails(self) -> None:
        self.install_fake_composer(audit_exit=1, test_exit=0)
        repo, base = self.init_repo("baseline-composer-advisory")
        self.write(repo / "composer.json", json.dumps({"require": {"vendor/vulnerable": "1.0.0"}, "scripts": {"test": "echo ok"}}))
        self.write(repo / "composer.lock", json.dumps({"packages": [{"name": "vendor/vulnerable", "version": "1.0.0"}], "packages-dev": []}))
        self.write(repo / "app" / "Demo.php", "<?php\nclass Demo {}\n")
        self.commit(repo, "legacy baseline import")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=head)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Dependencies"], "FAIL")
        self.assertIn("Composer audit found vulnerabilities", report)

    def test_composer_audit_accepts_validated_empty_dependency_set(self) -> None:
        sys.path.insert(0, str(ROOT / "pr-qa"))
        try:
            from adapters.base import PASS, PRContext
            from adapters.php import PhpAdapter
        finally:
            sys.path.pop(0)

        repo = self.tmp / "empty-composer-dependencies"
        self.write(repo / "composer.json", json.dumps({"require": {"php": ">=7.0"}}))
        self.write(repo / "composer.lock", json.dumps({"packages": [], "packages-dev": []}))
        fake_composer = self.bin / "composer"
        fake_composer.write_text(
            "#!/usr/bin/env bash\n"
            "if [ \"$1\" = audit ] && [ \"$2\" = --locked ]; then\n"
            "  printf '%s\\n' '{\"advisories\":{}}'\n"
            "  exit 0\n"
            "fi\n"
            "exit 2\n",
            encoding="utf-8",
        )
        fake_composer.chmod(0o755)
        ctx = PRContext(repo=repo, config={}, policy={}, changed_files=[])
        with mock.patch.dict(os.environ, {"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "")}):
            results = PhpAdapter().dependencies(ctx, [repo])
        self.assertEqual(results[0].status, PASS)
        self.assertIn("no external packages to audit", results[0].message)
        self.assertEqual(ctx.command_log, [])

    def test_composer_audit_keeps_external_dependencies_blocking(self) -> None:
        sys.path.insert(0, str(ROOT / "pr-qa"))
        try:
            from adapters.base import FAIL, PRContext
            from adapters.php import PhpAdapter
        finally:
            sys.path.pop(0)

        repo = self.tmp / "external-composer-dependencies"
        self.write(repo / "composer.json", json.dumps({"require": {"vendor/package": "1.0.0"}}))
        self.write(repo / "composer.lock", json.dumps({"packages": [{"name": "vendor/package", "version": "1.0.0"}], "packages-dev": []}))
        fake_composer = self.bin / "composer"
        fake_composer.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
        fake_composer.chmod(0o755)
        ctx = PRContext(repo=repo, config={}, policy={}, changed_files=[])
        with mock.patch.dict(os.environ, {"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "")}):
            results = PhpAdapter().dependencies(ctx, [repo])
        self.assertEqual(results[0].status, FAIL)
        self.assertIn("composer audit --locked --format=json", ctx.command_log[0]["command"])

    def test_additional_baseline_selects_only_exact_repository_and_pr(self) -> None:
        engine = load_engine_module()
        primary = {"repository": "Synergie-ITCI/roadsense-production-dashboard", "pr_number": 2}
        datamatics = {"repository": "Synergie-ITCI/datamatics", "pr_number": 17,
                      "relaxations": ["changed_file_count", "diff_size"]}
        policy = {"one_time_baseline_alignment": primary,
                  "one_time_baseline_alignments": [datamatics]}

        def context(repository: str, number: int):
            return engine.PRContext(
                repo=self.tmp, config={}, policy=policy, changed_files=[],
                event={"repository": {"full_name": repository},
                       "pull_request": {"number": number}},
            )

        self.assertEqual(engine.baseline_policy(context("Synergie-ITCI/datamatics", 17)), datamatics)
        self.assertEqual(engine.baseline_policy(context("Synergie-ITCI/datamatics", 18)), primary)
        self.assertEqual(engine.baseline_policy(context("Synergie-ITCI/roadsense-production-dashboard", 2)), primary)
        policy["one_time_baseline_alignments"].append(dict(datamatics))
        self.assertEqual(engine.baseline_policy(context("Synergie-ITCI/datamatics", 17)), {"enabled": False})

    def test_exact_large_change_relaxes_only_two_size_limits(self) -> None:
        engine = load_engine_module()
        ctx = engine.PRContext(
            repo=self.tmp, config={}, policy={},
            changed_files=[f"app/file-{index:03d}.php" for index in range(201)],
            additions=5001,
        )
        self.assertEqual(len(engine.risk_threshold_findings(ctx)), 2)
        cache = engine.context_cache(ctx)
        cache["baseline_authorized"] = True
        cache["baseline_policy"] = {"relaxations": ["changed_file_count", "diff_size"]}
        self.assertEqual(engine.risk_threshold_findings(ctx), [])
        self.assertFalse(engine.baseline_allows(ctx, "exact_approved_tree_secret_scan"))
        self.assertFalse(engine.baseline_allows(ctx, "historical_migration_count"))

    def test_authorized_baseline_with_migration_syntax_failure_still_fails(self) -> None:
        repo, base = self.init_repo("baseline-migration-failure")
        self.write(repo / "composer.json", json.dumps({"require": {}}))
        self.write(repo / "composer.lock", json.dumps({"packages": [], "packages-dev": []}))
        self.write(repo / "database" / "migrations" / "2026_08_12_000001_broken.php", "<?php\nfunction broken( {\n")
        self.commit(repo, "legacy baseline import")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=head)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=head,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            review_policy={"mergeable": True, "reviews": []},
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Lint"], "FAIL")
        self.assertIn("PHP syntax lint failed", report)

    def test_baseline_mode_fails_closed_for_wrong_repository_target_or_source(self) -> None:
        repo, base = self.init_repo("baseline-authorization-failures")
        self.write(repo / "docs" / "baseline.md", "baseline docs change\n")
        self.commit(repo, "legacy baseline import")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=head)

        cases = [
            {"repository": "Synergie-ITCI/saksham-backend", "base_ref": "main", "head_ref": "release/production-baseline-alignment-20260812", "needle": "repository `Synergie-ITCI/saksham-backend` is not authorized"},
            {"repository": "Synergie-ITCI/telemedicine-backend", "base_ref": "staging", "head_ref": "release/production-baseline-alignment-20260812", "needle": "target branch `staging` is not authorized"},
            {"repository": "Synergie-ITCI/telemedicine-backend", "base_ref": "main", "head_ref": "release/other-baseline", "needle": "source branch `release/other-baseline` is not authorized"},
            {"repository": "Synergie-ITCI/telemedicine-backend", "base_ref": "main", "head_ref": "agent/production-baseline", "needle": "source branch `agent/production-baseline` is not authorized"},
        ]
        for case in cases:
            with self.subTest(case=case["needle"]):
                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    base,
                    base_ref=case["base_ref"],
                    head_ref=case["head_ref"],
                    head_sha=head,
                    repository=case["repository"],
                    baseline_alignment=True,
                    body_extra=self.baseline_marker(),
                    policy_path=policy,
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "FAIL")
                self.assertIn(case["needle"], report)

    def test_baseline_authorization_removed_or_expired_fails_closed(self) -> None:
        repo, base = self.init_repo("baseline-expired")
        for index in range(3):
            self.write(repo / "docs" / f"baseline-{index}.md", "baseline docs change\n")
        self.commit(repo, "legacy baseline import")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        expired = self.baseline_policy_for(base_sha=base, head_sha=head, expires_after="2000-01-01T00:00:00Z")
        removed = self.baseline_policy_for(base_sha=base, head_sha=head, enabled=False)

        for policy in [expired, removed]:
            with self.subTest(policy=policy.name):
                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    base,
                    head_ref="release/production-baseline-alignment-20260812",
                    head_sha=head,
                    repository="Synergie-ITCI/telemedicine-backend",
                    baseline_alignment=True,
                    body_extra=self.baseline_marker(),
                    policy_path=policy,
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "FAIL")
                self.assertIn("authorization failed closed", report)

    def test_non_saurabh_authored_pr_blocks_without_independent_review(self) -> None:
        repo, base = self.init_repo("developer-no-review")
        self.write(repo / "README.md", "# regression\n\nDeveloper-authored change.\n")
        self.commit(repo, "docs: update developer fixture")
        for author in ["dev.ravi.ranjan", "dev.raveesh.yadav", "mohit.tiwari"]:
            with self.subTest(author=author):
                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo,
                    base,
                    base_ref="main",
                    head_ref="staging",
                    pr_author=author,
                    review_policy={"mergeable": True, "reviews": []},
                )
                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "FAIL")
                self.assertIn("Executive Release Authority approval is required", report)

    def test_bdpp_owner_authored_direct_main_pr_needs_no_other_reviewer(self) -> None:
        repo, base = self.init_repo("bdpp-owner-direct-main")
        self.write(repo / "README.md", "# BDPP\n\nOwner recovery correction.\n")
        self.commit(repo, "docs: record owner recovery")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo, base, base_ref="main", head_ref="fix/bdpp-production-resume-20261021",
            pr_author="SaurabhVermaIN", repository="Synergie-ITCI/BDPP",
            review_policy={"mergeable": True, "reviews": []},
        )
        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "PASS")

    def test_bdpp_developer_direct_main_pr_requires_current_head_owner_review(self) -> None:
        repo, base = self.init_repo("bdpp-developer-direct-main")
        self.write(repo / "README.md", "# BDPP\n\nDeveloper release correction.\n")
        self.commit(repo, "docs: record developer release")
        common = {"base_ref": "main", "head_ref": "fix/bdpp-developer-release", "head_sha": "HEAD",
                  "pr_author": "raveeshyadav1991", "repository": "Synergie-ITCI/BDPP"}
        cases = [
            ([], "FAIL"),
            ([{"user": {"login": "ravisynergie"}, "state": "APPROVED", "commit_id": "HEAD"}], "FAIL"),
            ([{"user": {"login": "SaurabhVermaIN"}, "state": "APPROVED", "commit_id": "old-head"}], "FAIL"),
            ([{"user": {"login": "SaurabhVermaIN"}, "state": "APPROVED", "commit_id": "HEAD"}], "PASS"),
        ]
        for reviews, expected in cases:
            with self.subTest(reviews=reviews):
                code, report, report_json, _ = self.run_engine_with_artifacts(
                    repo, base, **common,
                    review_policy={"source": "github_api", "mergeable": True, "reviews": reviews},
                )
                self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], expected)
                self.assertEqual(code == 0, expected == "PASS", report)

    def test_non_saurabh_authored_pr_allows_green_with_independent_review(self) -> None:
        repo, base = self.init_repo("developer-reviewed-green")
        self.write(repo / "README.md", "# regression\n\nReviewed developer change.\n")
        self.commit(repo, "docs: update reviewed developer fixture")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="staging",
            pr_author="dev.raveesh.yadav",
            review_policy={
                "mergeable": True,
                "reviews": [
                    {"user": {"login": "SaurabhVermaIN"}, "state": "APPROVED"},
                ],
            },
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "PASS")
        self.assertTrue(any("Executive Release Authority review requirement is satisfied" in result["message"] for result in report_json["results"]))

    def test_gate_c_approval_from_other_reviewer_fails(self) -> None:
        repo, base = self.init_repo("developer-reviewed-by-other")
        self.write(repo / "README.md", "# regression\n\nWrong reviewer.\n")
        self.commit(repo, "docs: update wrong reviewer fixture")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="staging",
            pr_author="dev.raveesh.yadav",
            review_policy={
                "mergeable": True,
                "reviews": [
                    {"user": {"login": "another.reviewer"}, "state": "APPROVED"},
                ],
            },
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "FAIL")
        self.assertIn("required_approver=SaurabhVermaIN", report)

    def test_gate_c_owner_latest_review_must_be_approved(self) -> None:
        repo, base = self.init_repo("owner-review-not-latest-approved")
        self.write(repo / "README.md", "# regression\n\nStale owner approval.\n")
        self.commit(repo, "docs: update stale owner review fixture")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="staging",
            pr_author="dev.raveesh.yadav",
            review_policy={
                "mergeable": True,
                "reviews": [
                    {"user": {"login": "SaurabhVermaIN"}, "state": "APPROVED"},
                    {"user": {"login": "SaurabhVermaIN"}, "state": "CHANGES_REQUESTED"},
                ],
            },
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "FAIL")
        self.assertIn("Executive Release Authority approval is required", report)

    def test_gate_c_review_evidence_unavailable_fails_closed(self) -> None:
        repo, base = self.init_repo("gate-c-review-evidence-unavailable")
        self.write(repo / "README.md", "# regression\n\nUnavailable review evidence.\n")
        self.commit(repo, "docs: update unavailable evidence fixture")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="staging",
            pr_author="dev.raveesh.yadav",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Review Policy"], "FAIL")
        self.assertIn("Independent review evidence is unavailable", report)

    def test_pr_cannot_disable_mandatory_gates(self) -> None:
        repo, base = self.init_repo("config-disable")
        self.write(repo / ".github" / "pr-qa.yml", "version: 1\ngates:\n  secrets: false\n  tests: false\n  protected_resources: false\n")
        self.write(repo / ".env", "TOKEN=\"super-secret-value\"\n")
        self.commit(repo, "chore: attempt qa bypass")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("Mandatory gate `secrets` cannot be disabled", report)

    def test_env_file_is_blocking_secret_failure(self) -> None:
        repo, base = self.init_repo("env-secret")
        self.write(repo / ".env", "PASSWORD=\"super-secret-value\"\n")
        self.commit(repo, "feat: add env")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("environment file committed", report)

    def test_base64_secret_is_detected(self) -> None:
        repo, base = self.init_repo("encoded-secret")
        self.write(repo / "app.py", "TOKEN_B64 = 'Z2hwX2Zha2VmYWtlZmFrZWZha2VmYWtlZmFrZWZha2VmYWtl'\n")
        self.commit(repo, "feat: encoded token")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("base64-encoded GitHub token", report)

    def test_nested_node_modules_is_generated_artifact_failure(self) -> None:
        repo, base = self.init_repo("nested-generated")
        self.write(repo / "frontend" / "node_modules" / "left-pad" / "index.js", "module.exports = 1\n")
        self.commit(repo, "feat: add cached dependency")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("generated artifact path changed", report)

    def test_approved_governance_hidden_asset_is_not_integrity_failure(self) -> None:
        repo, base = self.init_repo("approved-governance-asset")
        self.write(repo / ".gitleaks.toml", "[allowlist]\ndescription = \"test config\"\n")
        self.commit(repo, "chore: add gitleaks governance config")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertEqual(code, 0)
        self.assertNotIn("unexpected hidden file or directory `.gitleaks.toml`", report)
        self.assertIn("Protected resources changed", report)

    def test_approved_gitleaksignore_hidden_asset_is_not_integrity_failure(self) -> None:
        repo, base = self.init_repo("approved-gitleaksignore-asset")
        self.write(repo / ".gitleaksignore", "deadbeef:app.py:generic-api-key:1\n")
        self.commit(repo, "chore: add gitleaks exact-fingerprint allowlist")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertEqual(code, 0)
        self.assertNotIn("unexpected hidden file or directory `.gitleaksignore`", report)
        self.assertIn("Protected resources changed", report)

    def test_unknown_hidden_file_still_fails(self) -> None:
        repo, base = self.init_repo("unknown-hidden")
        self.write(repo / ".unknownrc", "setting=true\n")
        self.commit(repo, "chore: add unknown hidden config")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("unexpected hidden file or directory `.unknownrc`", report)

    def test_datamatics_reviewed_htaccess_protections_pass_only_at_verified_paths(self) -> None:
        repo, base = self.init_repo("datamatics-reviewed-htaccess")
        self.write(repo / "application" / ".htaccess", (
            "<IfModule authz_core_module>\n"
            "    Require all denied\n"
            "</IfModule>\n"
            "<IfModule !authz_core_module>\n"
            "    Deny from all\n"
            "</IfModule>\n"
        ))
        self.write(repo / "assets" / "uploads" / ".htaccess", (
            "# Uploaded files are data, never code: block script execution and directory listing.\n"
            "Options -Indexes -ExecCGI\n"
            '<FilesMatch "\\.(?i:php\\d?|phtml|phar|pl|py|cgi|sh|asp|aspx|jsp|htaccess)$">\n'
            "    Require all denied\n"
            "</FilesMatch>\n"
            "<IfModule mod_php.c>\n"
            "    php_flag engine off\n"
            "</IfModule>\n"
            "<IfModule mod_php7.c>\n"
            "    php_flag engine off\n"
            "</IfModule>\n"
        ))
        self.commit(repo, "fix: restore reviewed web server protections")

        _, report, result, _ = self.run_engine_with_artifacts(
            repo, base, static_only=True, repository="Synergie-ITCI/datamatics",
        )
        self.assertNotIn("unexpected hidden file or directory `.htaccess`", report)
        self.assertNotEqual(result["summary"]["gate_statuses"]["Repository Integrity"], "FAIL")

        self.write(repo / "assets" / "uploads" / ".htaccess", "Options +Indexes +ExecCGI\n")
        self.commit(repo, "test: add unsafe Apache directives")
        _, report, _, _ = self.run_engine_with_artifacts(
            repo, base, static_only=True, repository="Synergie-ITCI/datamatics",
        )
        self.assertIn("unexpected hidden file or directory `.htaccess`", report)

    def test_reviewed_htaccess_is_not_global_or_location_agnostic(self) -> None:
        repo, base = self.init_repo("unrelated-reviewed-htaccess")
        self.write(repo / "application" / ".htaccess", (
            "<IfModule authz_core_module>\n"
            "    Require all denied\n"
            "</IfModule>\n"
            "<IfModule !authz_core_module>\n"
            "    Deny from all\n"
            "</IfModule>\n"
        ))
        self.commit(repo, "test: add same Apache file in unrelated repository")
        _, report, _, _ = self.run_engine_with_artifacts(
            repo, base, static_only=True, repository="Synergie-ITCI/other-app",
        )
        self.assertIn("unexpected hidden file or directory `.htaccess`", report)

    def test_bridgestone_upload_limits_pass_only_with_reviewed_bytes_in_that_repository(self) -> None:
        repo, base = self.init_repo("bridgestone-upload-limits")
        reviewed = (
            "; Per-site PHP-FPM limits (shared host: do not raise these in the server-wide php.ini).\n"
            "; Prescription uploads allow 10 files of 10 MB each in one request.\n"
            "upload_max_filesize = 10M\n"
            "post_max_size = 105M\n"
        )
        self.write(repo / "public" / ".user.ini", reviewed)
        self.commit(repo, "fix: raise upload limits for one site")
        finding = "unexpected hidden file or directory `.user.ini`"
        bridgestone = "Synergie-ITCI/bridgestone.synergieinsights.in"

        _, report, _, _ = self.run_engine_with_artifacts(repo, base, static_only=True, repository=bridgestone)
        self.assertNotIn(finding, report)
        _, report, _, _ = self.run_engine_with_artifacts(repo, base, static_only=True, repository="Synergie-ITCI/other-app")
        self.assertIn(finding, report)

        self.write(repo / "public" / ".user.ini", reviewed + "auto_prepend_file = /tmp/x.php\n")
        self.commit(repo, "test: add an unreviewed directive")
        _, report, _, _ = self.run_engine_with_artifacts(repo, base, static_only=True, repository=bridgestone)
        self.assertIn(finding, report)

    def test_react_native_bootstrap_files_are_narrowly_allowed(self) -> None:
        repo, base = self.init_repo("react-native-bootstrap")
        self.write(
            repo / "package.json",
            json.dumps({"dependencies": {"react-native": "0.87.0"}, "devDependencies": {}}),
        )
        self.write(repo / ".watchmanconfig", "{}\n")
        self.write(repo / ".bundle" / "config", 'BUNDLE_PATH: "vendor/bundle"\nBUNDLE_FORCE_RUBY_PLATFORM: 1\n')
        self.write(repo / "ios" / ".xcode.env", "export NODE_BINARY=$(command -v node)\n")
        self.write(
            repo / "android" / "gradle" / "wrapper" / "gradle-wrapper.properties",
            "distributionUrl=https\\://services.gradle.org/distributions/gradle-9.4.1-bin.zip\n",
        )
        self.write_bytes(repo / "android" / "gradle" / "wrapper" / "gradle-wrapper.jar", b"PK\x03\x04\x00gradle-wrapper")
        self.write(
            repo / "android" / "app" / "build.gradle",
            "signingConfigs { debug { storeFile file('debug.keystore') storePassword 'android' keyAlias 'androiddebugkey' keyPassword 'android' } }\n",
        )
        self.write_bytes(repo / "android" / "app" / "debug.keystore", b"\x00android-debug-keystore")
        self.write(repo / "android" / "gradlew.bat", "@rem Gradle wrapper script \r\nset DIRNAME=%~dp0\r\n")
        self.commit(repo, "chore: add react native bootstrap files")

        code, report = self.run_engine(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertNotIn("unexpected hidden file or directory", report)
        self.assertNotIn("binary file type is not allowed", report)

    def test_react_native_release_keystore_remains_blocked(self) -> None:
        repo, base = self.init_repo("react-native-release-keystore")
        self.write(
            repo / "package.json",
            json.dumps({"dependencies": {"react-native": "0.87.0"}, "devDependencies": {}}),
        )
        self.write(repo / "android" / "settings.gradle", "pluginManagement {}\n")
        self.write(repo / "ios" / "README.md", "native project marker\n")
        self.write_bytes(repo / "android" / "app" / "release.keystore", b"\x00production-signing")
        self.commit(repo, "chore: add release keystore")

        code, report = self.run_engine(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertIn("android/app/release.keystore: binary file type is not allowed", report)

    def test_react_native_secret_bearing_hidden_config_remains_blocked(self) -> None:
        repo, base = self.init_repo("react-native-hidden-secret")
        self.write(
            repo / "package.json",
            json.dumps({"dependencies": {"react-native": "0.87.0"}, "devDependencies": {}}),
        )
        self.write(repo / "android" / "settings.gradle", "pluginManagement {}\n")
        self.write(repo / "ios" / ".xcode.env", 'API_TOKEN="super-secret-value"\n')
        self.commit(repo, "chore: add secret-bearing xcode env")

        code, report = self.run_engine(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertIn("unexpected hidden file or directory `.xcode.env`", report)
        self.assertIn("generic credential assignment", report)

    def test_watchmanconfig_without_react_native_markers_still_fails(self) -> None:
        repo, base = self.init_repo("watchman-non-react-native")
        self.write(repo / ".watchmanconfig", "{}\n")
        self.commit(repo, "chore: add watchman config")

        code, report = self.run_engine(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertIn("unexpected hidden file or directory `.watchmanconfig`", report)

    def test_react_native_uses_node_audit_ci_and_skips_generic_native_builds(self) -> None:
        npm_log = self.tmp / "npm.log"
        fake_npm = self.bin / "npm"
        fake_npm.write_text(
            f"""#!/usr/bin/env bash
printf '%s\\n' "$*" >> {npm_log}
exit 0
""",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)
        fake_swift = self.bin / "swift"
        fake_swift.write_text("#!/usr/bin/env bash\nexit 99\n", encoding="utf-8")
        fake_swift.chmod(0o755)

        repo, base = self.init_repo("react-native-runtime")
        self.write(
            repo / "package.json",
            json.dumps(
                {
                    "dependencies": {"react-native": "0.87.0"},
                    "scripts": {
                        "audit:ci": "node scripts/audit-with-risk-acceptance.mjs",
                        "build": "tsc -p tsconfig.json",
                    },
                    "license": "UNLICENSED",
                }
            ),
        )
        self.write(repo / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.write(repo / "src" / "app.ts", "export const ready = true;\n")
        self.write(repo / "scripts" / "audit-with-risk-acceptance.mjs", 'console.log("accepted audit remains visible");\n')
        self.write(repo / "android" / "settings.gradle", "pluginManagement {}\n")
        self.write(repo / "ios" / "SynergieGiving.xcodeproj" / "project.pbxproj", "// !$*UTF8*$!\n")
        self.commit(repo, "feat: add react native runtime fixture")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base)
        npm_commands = npm_log.read_text(encoding="utf-8")

        self.assertEqual(code, 0, report)
        self.assertIn("run audit:ci", npm_commands)
        self.assertNotIn("audit --audit-level", npm_commands)
        self.assertNotIn("Gradle assemble failed", report)
        self.assertNotIn("Swift dependency vulnerability audit requires configured tooling", report)
        self.assertTrue(
            any(
                result["gate"] == "Dependencies"
                and result["technology"] == "Node.js"
                and result["status"] == "PASS"
                and "`audit:ci` dependency audit passed" in result["message"]
                for result in report_json["results"]
            )
        )

    def test_subdirectory_node_project_runs_commands_from_project_root(self) -> None:
        npm_log = self.tmp / "subdir-node-npm.log"
        fake_npm = self.bin / "npm"
        fake_npm.write_text(
            f"""#!/usr/bin/env bash
printf '%s|%s\\n' "$PWD" "$*" >> {npm_log}
if [ "$PWD" = "{self.tmp}/subdir-node-root" ] && [ "$1" = "run" ]; then
  exit 37
fi
if [ "$1" = "audit" ]; then
  printf '{{"metadata":{{"vulnerabilities":{{"high":0,"critical":0}}}},"vulnerabilities":{{}}}}\\n'
fi
exit 0
""",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)

        repo, _ = self.init_repo("subdir-node-root")
        self.write(repo / "package.json", json.dumps({"scripts": {"lint": "eslint .", "build": "vite build"}, "devDependencies": {"vite": "1.0.0"}}))
        self.write(repo / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.commit(repo, "chore: baseline stale root package")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.write(
            repo / "frontend" / "package.json",
            json.dumps(
                {
                    "scripts": {"format:check": "prettier --check .", "lint": "eslint .", "build": "vite build"},
                    "devDependencies": {"prettier": "3.0.0", "eslint": "9.0.0", "vite": "6.0.0"},
                }
            ),
        )
        self.write(repo / "frontend" / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.write(repo / "frontend" / "src" / "app.ts", "export const ready = true;\n")
        self.commit(repo, "feat: add real frontend project")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, review_policy={"mergeable": True, "reviews": []})
        npm_commands = npm_log.read_text(encoding="utf-8")

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Lint"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Build"], "PASS")
        self.assertIn(f"{repo / 'frontend'}|run lint", npm_commands)
        self.assertIn(f"{repo / 'frontend'}|run build", npm_commands)
        self.assertNotIn(f"{repo}|run lint", npm_commands)
        self.assertNotIn(f"{repo}|run build", npm_commands)

    def test_root_node_project_behavior_is_preserved(self) -> None:
        npm_log = self.tmp / "root-node-npm.log"
        fake_npm = self.bin / "npm"
        fake_npm.write_text(
            f"""#!/usr/bin/env bash
printf '%s|%s\\n' "$PWD" "$*" >> {npm_log}
if [ "$1" = "audit" ]; then
  printf '{{"metadata":{{"vulnerabilities":{{"high":0,"critical":0}}}},"vulnerabilities":{{}}}}\\n'
fi
exit 0
""",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)

        repo, base = self.init_repo("root-node-project")
        self.write(
            repo / "package.json",
            json.dumps(
                {
                    "scripts": {"format:check": "prettier --check .", "lint": "eslint .", "build": "vite build"},
                    "devDependencies": {"prettier": "3.0.0", "eslint": "9.0.0", "vite": "6.0.0"},
                }
            ),
        )
        self.write(repo / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.write(repo / "src" / "app.ts", "export const ready = true;\n")
        self.commit(repo, "feat: add root frontend project")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, review_policy={"mergeable": True, "reviews": []})
        npm_commands = npm_log.read_text(encoding="utf-8")

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Lint"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Build"], "PASS")
        self.assertIn(f"{repo}|run lint", npm_commands)
        self.assertIn(f"{repo}|run build", npm_commands)

    def test_two_independent_nested_node_projects_both_run(self) -> None:
        npm_log = self.tmp / "two-nested-node-npm.log"
        fake_npm = self.bin / "npm"
        fake_npm.write_text(
            f"""#!/usr/bin/env bash
printf '%s|%s\\n' "$PWD" "$*" >> {npm_log}
if [ "$1" = "audit" ]; then
  printf '{{"metadata":{{"vulnerabilities":{{"high":0,"critical":0}}}},"vulnerabilities":{{}}}}\\n'
fi
exit 0
""",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)

        repo, base = self.init_repo("two-nested-node")
        for project in ["admin-ui", "applicant-ui"]:
            self.write(
                repo / project / "package.json",
                json.dumps({"scripts": {"lint": "eslint .", "build": "vite build"}, "devDependencies": {"eslint": "9.0.0", "vite": "6.0.0"}}),
            )
            self.write(repo / project / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
            self.write(repo / project / "src" / "app.ts", f"export const project = '{project}';\n")
        self.commit(repo, "feat: add two frontend projects")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, review_policy={"mergeable": True, "reviews": []})
        npm_commands = npm_log.read_text(encoding="utf-8")

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Lint"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Build"], "PASS")
        self.assertIn(f"{repo / 'admin-ui'}|run lint", npm_commands)
        self.assertIn(f"{repo / 'applicant-ui'}|run lint", npm_commands)
        self.assertIn(f"{repo / 'admin-ui'}|run build", npm_commands)
        self.assertIn(f"{repo / 'applicant-ui'}|run build", npm_commands)

    def test_root_and_nested_node_apps_both_run_when_both_changed(self) -> None:
        npm_log = self.tmp / "root-and-nested-node-npm.log"
        fake_npm = self.bin / "npm"
        fake_npm.write_text(
            f"""#!/usr/bin/env bash
printf '%s|%s\\n' "$PWD" "$*" >> {npm_log}
if [ "$1" = "audit" ]; then
  printf '{{"metadata":{{"vulnerabilities":{{"high":0,"critical":0}}}},"vulnerabilities":{{}}}}\\n'
fi
exit 0
""",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)

        repo, base = self.init_repo("root-and-nested-node")
        self.write(
            repo / "package.json",
            json.dumps({"scripts": {"lint": "eslint .", "build": "vite build"}, "devDependencies": {"eslint": "9.0.0", "vite": "6.0.0"}}),
        )
        self.write(repo / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.write(repo / "src" / "root-app.ts", "export const root = true;\n")
        self.write(
            repo / "frontend" / "package.json",
            json.dumps({"scripts": {"lint": "eslint .", "build": "vite build"}, "devDependencies": {"eslint": "9.0.0", "vite": "6.0.0"}}),
        )
        self.write(repo / "frontend" / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.write(repo / "frontend" / "src" / "app.ts", "export const nested = true;\n")
        self.commit(repo, "feat: add root and nested node apps")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, review_policy={"mergeable": True, "reviews": []})
        npm_commands = npm_log.read_text(encoding="utf-8")

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Lint"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Build"], "PASS")
        self.assertIn(f"{repo}|run lint", npm_commands)
        self.assertIn(f"{repo / 'frontend'}|run lint", npm_commands)
        self.assertIn(f"{repo}|run build", npm_commands)
        self.assertIn(f"{repo / 'frontend'}|run build", npm_commands)

    def test_scholarship_shaped_root_placeholder_does_not_run_node_gates_at_repo_root(self) -> None:
        npm_log = self.tmp / "scholarship-shaped-node-npm.log"
        fake_npm = self.bin / "npm"
        fake_npm.write_text(
            f"""#!/usr/bin/env bash
printf '%s|%s\\n' "$PWD" "$*" >> {npm_log}
if [ "$PWD" = "{self.tmp}/scholarship-shaped-node" ] && [ "$1" = "run" ]; then
  exit 37
fi
if [ "$1" = "audit" ]; then
  printf '{{"metadata":{{"vulnerabilities":{{"high":0,"critical":0}}}},"vulnerabilities":{{}}}}\\n'
fi
exit 0
""",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)

        repo, _ = self.init_repo("scholarship-shaped-node")
        self.write(
            repo / "package.json",
            json.dumps({"scripts": {"lint": "eslint .", "build": "vite build"}, "devDependencies": {"eslint": "9.0.0", "vite": "6.0.0"}}),
        )
        self.write(repo / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.commit(repo, "chore: baseline root package metadata")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.write(repo / "scripts" / "scan-todos.js", "console.log('tooling changed');\n")
        self.write(
            repo / "scholarship-frontend" / "package.json",
            json.dumps({"scripts": {"lint": "eslint .", "build": "vite build"}, "devDependencies": {"eslint": "9.0.0", "vite": "6.0.0"}}),
        )
        self.write(repo / "scholarship-frontend" / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.write(repo / "scholarship-frontend" / "vite.config.mjs", "export default {};\n")
        self.write(repo / "scholarship-frontend" / "src" / "app.ts", "export const ready = true;\n")
        self.commit(repo, "feat: add changed scholarship frontend")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, review_policy={"mergeable": True, "reviews": []})
        npm_commands = npm_log.read_text(encoding="utf-8")

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Lint"], "PASS")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Build"], "PASS")
        self.assertIn(f"{repo / 'scholarship-frontend'}|run lint", npm_commands)
        self.assertIn(f"{repo / 'scholarship-frontend'}|run build", npm_commands)
        self.assertNotIn(f"{repo}|run lint", npm_commands)
        self.assertNotIn(f"{repo}|run build", npm_commands)

    def test_pre_existing_node_high_audit_finding_is_inherited_baseline_warning(self) -> None:
        self.install_fake_node_audit()
        repo, _ = self.init_repo("node-audit-inherited")
        self.write(repo / "package.json", json.dumps({"dependencies": {"legacy-bad": "1.0.0"}}))
        self.write(repo / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.write(repo / "src" / "app.js", "console.log('base');\n")
        self.commit(repo, "chore: baseline vulnerable dependency")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.write(repo / "src" / "app.js", "console.log('changed');\n")
        self.commit(repo, "feat: change app without dependency change")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, review_policy={"mergeable": True, "reviews": []})

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Dependencies"], "WARNING")
        self.assertIn("Inherited baseline dependency vulnerabilities", report)

    def test_new_node_high_audit_finding_still_fails(self) -> None:
        self.install_fake_node_audit()
        repo, _ = self.init_repo("node-audit-new")
        self.write(repo / "package.json", json.dumps({"dependencies": {"legacy-bad": "1.0.0"}}))
        self.write(repo / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {}}))
        self.write(repo / "src" / "app.js", "console.log('base');\n")
        self.commit(repo, "chore: baseline vulnerable dependency")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.write(repo / "package.json", json.dumps({"dependencies": {"legacy-bad": "1.0.0", "new-bad": "1.0.0"}}))
        self.write(repo / "src" / "app.js", "console.log('changed');\n")
        self.commit(repo, "feat: add newly vulnerable dependency")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, review_policy={"mergeable": True, "reviews": []})

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Dependencies"], "FAIL")
        self.assertIn("Dependency audit found high or critical vulnerabilities", report)

    def test_codeowners_modification_fails(self) -> None:
        repo, base = self.init_repo("codeowners-change")
        self.write(repo / ".github" / "CODEOWNERS", "* @attacker\n")
        self.commit(repo, "chore: change owners")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("CODEOWNERS changes are not allowed", report)

    def test_codeowners_additive_protected_path_maintenance_passes(self) -> None:
        repo, base = self.init_repo_with_migration_protection("codeowners-maintenance")
        self.write(
            repo / ".github" / "CODEOWNERS",
            ".github/** @SaurabhVermaIN\n"
            "apps/api/alembic/versions/** @SaurabhVermaIN\n",
        )
        self.commit(repo, "chore: add migration codeowner")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertIn("Controlled CODEOWNERS maintenance added protected-path coverage", report)
        self.assertIn("apps/api/alembic/versions/** @SaurabhVermaIN", report)

    def test_codeowners_additive_maintenance_rejects_unverified_owner(self) -> None:
        repo, base = self.init_repo_with_migration_protection("codeowners-maintenance-unverified-owner")
        self.write(
            repo / ".github" / "CODEOWNERS",
            ".github/** @SaurabhVermaIN\n"
            "apps/api/alembic/versions/** @Synergie-ITCI/database-admins\n",
        )
        self.commit(repo, "chore: add migration codeowner")

        code, report = self.run_engine(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertIn("new owners are not already present in base CODEOWNERS", report)

    def test_codeowners_additive_maintenance_rejects_bundled_app_changes(self) -> None:
        repo, base = self.init_repo_with_migration_protection("codeowners-maintenance-bundled")
        self.write(
            repo / ".github" / "CODEOWNERS",
            ".github/** @SaurabhVermaIN\n"
            "apps/api/alembic/versions/** @SaurabhVermaIN\n",
        )
        self.write(repo / "apps" / "api" / "alembic" / "versions" / "001_create_table.py", "# migration\n")
        self.commit(repo, "chore: add migration codeowner")

        code, report = self.run_engine(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertIn("CODEOWNERS maintenance PRs may change only one CODEOWNERS file", report)

    def test_programme_platform_governed_aws_iac_requires_review_without_blocking_static_qa(self) -> None:
        repo, base = self.init_repo("programme-platform-aws-iac")
        self.write(repo / "infra" / "aws" / "main.tf", 'terraform {\n  required_version = ">= 1.6.0"\n}\n')
        self.write(
            repo / "infra" / "aws" / "README.md",
            "Plan only in PRs. Do not run `tofu apply` from a workstation. Production needs approval.\n",
        )
        self.commit(repo, "chore: add governed aws iac")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="development",
            head_ref="infra/aws-env-governance-20260911",
            repository="Synergie-ITCI/programme-management-platform",
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
        self.assertIn("GOVERNED_CRITICAL_INFRASTRUCTURE", report)
        self.assertIn("authorized reviewers and required status checks remain mandatory", report)
        self.assertIn("PR-QA does not authorize apply or deployment", report)

    def test_programme_application_preflight_source_remains_governed_with_test_change(self) -> None:
        repo, base = self.init_repo("programme-application-preflight")
        for path in (
            ".github/workflows/fieldzilla-production-hosting.yml",
            "deploy/production/application_preflight.py",
            "deploy/production/hosting/README.md",
            "apps/api/tests/architecture/test_production_application_preflight.py",
        ):
            self.write(repo / path, "Read-only production application prerequisite check.\n")
        self.commit(repo, "ci: check production application prerequisites")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            repository="Synergie-ITCI/programme-management-platform",
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
        self.assertIn(
            "deploy/production/application_preflight.py: GOVERNED_CRITICAL_INFRASTRUCTURE",
            report,
        )

    def test_governed_aws_iac_allows_required_opentofu_lockfile(self) -> None:
        repo, base = self.init_repo("programme-platform-aws-lockfile")
        self.write(
            repo / "infra" / "aws" / ".terraform.lock.hcl",
            '# This file is maintained automatically by "tofu init".\n',
        )
        self.commit(repo, "ci: add opentofu lockfile")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="development",
            head_ref="chore/fieldzilla-opentofu-lockfile",
            repository="Synergie-ITCI/programme-management-platform",
        )

        self.assertEqual(code, 0, report)
        self.assertNotIn("unexpected hidden file or directory `.terraform.lock.hcl`", report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertIn("GOVERNED_CRITICAL_INFRASTRUCTURE", report)

    def test_governed_aws_iac_lockfile_exception_remains_path_scoped(self) -> None:
        repo, base = self.init_repo("programme-platform-root-lockfile")
        self.write(repo / ".terraform.lock.hcl", '# root lockfile remains blocked\n')
        self.commit(repo, "ci: add root opentofu lockfile")

        code, report = self.run_engine(
            repo,
            base,
            static_only=True,
        )

        self.assertNotEqual(code, 0)
        self.assertIn("unexpected hidden file or directory `.terraform.lock.hcl`", report)

    def test_governed_aws_iac_lockfile_exception_is_repository_scoped(self) -> None:
        repo, base = self.init_repo_with_migration_protection("other-aws-lockfile")
        self.write(repo / "infra" / "aws" / ".terraform.lock.hcl", '# lockfile in unmatched repo\n')
        self.commit(repo, "ci: add opentofu lockfile")

        code, report = self.run_engine(
            repo,
            base,
            static_only=True,
        )

        self.assertNotEqual(code, 0)
        self.assertIn("unexpected hidden file or directory `.terraform.lock.hcl`", report)
        self.assertNotIn("GOVERNED_CRITICAL_INFRASTRUCTURE", report)

    def test_governed_aws_iac_other_hidden_files_remain_blocked(self) -> None:
        repo, base = self.init_repo("programme-platform-hidden-iac-config")
        self.write(repo / "infra" / "aws" / ".terraformrc", "plugin_cache_dir = \".terraform.d/plugin-cache\"\n")
        self.commit(repo, "ci: add hidden terraform config")

        code, report = self.run_engine(
            repo,
            base,
            static_only=True,
        )

        self.assertNotEqual(code, 0)
        self.assertIn("unexpected hidden file or directory `.terraformrc`", report)

    def test_governed_aws_iac_exception_is_repository_scoped(self) -> None:
        repo, base = self.init_repo_with_migration_protection("other-aws-iac")
        self.write(repo / "infra" / "aws" / "main.tf", 'terraform {\n  required_version = ">= 1.6.0"\n}\n')
        self.commit(repo, "chore: add aws iac")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="development",
            head_ref="infra/aws-env-governance-20260911",
            repository="Synergie-ITCI/other-application",
        )

        self.assertNotEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("GOVERNED_CRITICAL_INFRASTRUCTURE", report)

    def test_codeowners_bootstrap_allows_pr_qa_caller_recovery(self) -> None:
        repo = self.tmp / "codeowners-bootstrap"
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "qa@example.invalid")
        self.git(repo, "config", "user.name", "QA Regression")
        self.write(repo / ".github" / "pr-qa.yml", self.base_config())
        self.write(repo / "README.md", "# regression\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: baseline")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "fix/pr-qa-v1-rc5")

        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            "name: PR Quality Assurance\non: [pull_request]\njobs:\n  pr-qa:\n    uses: Synergie-ITCI/.github/.github/workflows/pr-qa.yml@pr-qa-v1-rc5\n",
        )
        self.commit(repo, "ci: enable pr qa governance")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertEqual(code, 0)
        self.assertIn("Base CODEOWNERS bootstrap detected", report)

    def init_fresh_onboarding_repo(self, name: str, base_files: dict[str, str] | None = None) -> tuple[Path, str]:
        repo = self.tmp / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "qa@example.invalid")
        self.git(repo, "config", "user.name", "QA Regression")
        self.write(repo / "README.md", "# fresh onboarding\n")
        for rel, text in (base_files or {}).items():
            self.write(repo / rel, text)
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: baseline")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "chore/governance-onboarding")
        return repo, base

    def canonical_caller_template(self) -> str:
        return (ROOT / "examples" / "caller-workflow.yml").read_text(encoding="utf-8")

    def canonical_pr_template(self) -> str:
        return (ROOT / "examples" / "pull_request_template.md").read_text(encoding="utf-8")

    def assert_fresh_onboarding_warning(self, report_json: dict, report: str) -> None:
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertIn("Canonical fresh PR-QA onboarding matched the authoritative central templates", report)

    def test_canonical_fresh_onboarding_generated_four_files(self) -> None:
        import runpy

        repo, base = self.init_fresh_onboarding_repo("fresh-four")
        install = runpy.run_path(str(ROOT / "tools/onboard_repo.py"))["install_bootstrap_files"]
        self.assertEqual(set(install(repo, "development")), {
            ".github/workflows/pr-qa.yml", ".github/pull_request_template.md", "AGENTS.md", "CLAUDE.md",
        })
        self.commit(repo, "chore(governance): onboard central PR QA")
        code, report, machine, _ = self.run_engine_with_artifacts(
            repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding",
        )
        self.assertEqual(code, 0, report)
        self.assert_fresh_onboarding_warning(machine, report)

    def test_fresh_onboarding_four_files_rejects_ignored_gitlink_change(self) -> None:
        import runpy

        repo, first = self.init_fresh_onboarding_repo("four-ignored-gitlink", {
            ".gitmodules": '[submodule "lib"]\n\tpath = lib\n\turl = ./lib\n\tignore = all\n',
        })
        # Two real local commit objects, without fetching or initializing a submodule.
        self.git(repo, "update-index", "--add", "--cacheinfo", f"160000,{first},lib")
        self.git(repo, "commit", "-qm", "chore: baseline with gitlink")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        install = runpy.run_path(str(ROOT / "tools/onboard_repo.py"))["install_bootstrap_files"]
        paths = install(repo, "development")
        self.git(repo, "add", "--", *paths)
        self.git(repo, "update-index", "--cacheinfo", f"160000,{base},lib")
        self.git(repo, "commit", "-qm", "chore: onboard with changed gitlink")

        self.assertNotEqual(first, base)
        for ref, oid in ((base, first), ("HEAD", base)):
            self.assertEqual(self.git(repo, "ls-tree", ref, "--", "lib").stdout.strip(),
                             f"160000 commit {oid}\tlib")
        visible = self.git(repo, "diff", "--no-renames", "--name-only", base, "HEAD", "--")
        self.assertEqual(set(visible.stdout.splitlines()), set(paths))
        code, report, machine, _ = self.run_engine_with_artifacts(
            repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding",
        )
        self.assertNotEqual(code, 0, report)
        self.assertEqual(machine["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertIn("Protected resources changed but base-branch CODEOWNERS was not found", report)

    def test_fresh_onboarding_four_files_requires_exact_additions(self) -> None:
        import runpy

        engine = load_engine_module()
        install = runpy.run_path(str(ROOT / "tools/onboard_repo.py"))["install_bootstrap_files"]
        caller, template = ".github/workflows/pr-qa.yml", ".github/pull_request_template.md"
        protected = [caller, template]
        files = protected + ["AGENTS.md", "CLAUDE.md"]
        cases = [(op, path) for op in ("alter", "existing", "missing") for path in files]
        cases += [("existing", path) for path in (*sorted(engine.CODEOWNERS_PATHS), ".github/pr-qa.yml")]
        cases += [("extra", "unrelated.txt"), ("delete", "README.md"), ("mode", "AGENTS.md"),
                  ("symlink", "CLAUDE.md"), ("crlf", caller), ("rename", "README.md")]
        for i, (op, path) in enumerate(cases):
            with self.subTest(op=op, path=path):
                prior = {path: "existing\n"} if op == "existing" else {}
                repo, base = self.init_fresh_onboarding_repo(f"four-{i}", prior)
                if path == ".github/pr-qa.yml":
                    self.git(repo, "update-ref", "refs/remotes/origin/development", base)
                target = repo / path
                if op == "existing" and path in files:
                    target.unlink()
                install(repo, "development")
                if op in ("alter", "extra"):
                    target.write_bytes((target.read_bytes() if target.exists() else b"") + b"extra\n")
                elif op in ("missing", "delete"):
                    target.unlink()
                elif op == "rename":
                    target.rename(repo / "moved.md")
                elif op == "mode":
                    target.chmod(0o755)
                elif op == "symlink":
                    target.unlink()
                    target.symlink_to("AGENTS.md")
                elif op == "crlf":
                    target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n"))
                self.commit(repo, "chore: exercise onboarding boundary")
                # Even a filtered inventory cannot hide another change from the tree check.
                ctx = engine.PRContext(repo=repo, config={}, policy={}, changed_files=files,
                                       base_ref="development", head_ref="chore/governance-onboarding")
                evidence = {"base_sha": base, "diff_range": f"{base}...HEAD"}
                self.assertFalse(engine.is_canonical_fresh_pr_qa_onboarding(ctx, evidence, protected))

    def test_canonical_fresh_onboarding_adds_both_bootstrap_files_warning(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-both")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template())
        self.write(repo / ".github" / "pull_request_template.md", self.canonical_pr_template())
        self.commit(repo, "chore: onboard central pr qa")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertEqual(code, 0, report)
        self.assert_fresh_onboarding_warning(report_json, report)

    def test_canonical_fresh_onboarding_only_caller_new_template_already_base_warning(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-caller-only", {".github/pull_request_template.md": self.canonical_pr_template()})
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template())
        self.commit(repo, "chore: onboard central pr qa")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertEqual(code, 0, report)
        self.assert_fresh_onboarding_warning(report_json, report)

    def test_template_only_new_with_existing_caller_is_not_fresh_onboarding(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-template-only", {".github/workflows/pr-qa.yml": self.canonical_caller_template()})
        self.write(repo / ".github" / "pull_request_template.md", self.canonical_pr_template())
        self.commit(repo, "chore: add pull request template")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical fresh PR-QA onboarding", report)

    def test_fresh_onboarding_with_application_file_still_blocks(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-app-file")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template())
        self.write(repo / "app" / "Http" / "Controller.php", "<?php\n")
        self.commit(repo, "chore: onboard with app file")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical fresh PR-QA onboarding", report)

    def test_fresh_onboarding_with_arbitrary_third_file_still_blocks(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-third-file")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template())
        self.write(repo / ".github" / "README.md", "extra governance file\n")
        self.commit(repo, "chore: onboard with extra file")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical fresh PR-QA onboarding", report)

    def test_fresh_onboarding_with_repo_local_pr_qa_config_still_blocks(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-repo-config")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template())
        self.write(repo / ".github" / "pr-qa.yml", "version: 1\n")
        self.commit(repo, "chore: onboard with repo config")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical fresh PR-QA onboarding", report)

    def test_codeowners_file_is_not_accepted_by_fresh_onboarding_exception(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-codeowners")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template())
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        self.commit(repo, "chore: onboard with codeowners")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertIn("Base CODEOWNERS bootstrap detected", report)
        self.assertNotIn("Canonical fresh PR-QA onboarding", report)

    def test_codeowners_bootstrap_rejects_non_saurabh_owner(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("codeowners-bootstrap-wrong-owner")
        self.write(repo / ".github" / "CODEOWNERS", "* @Synergie-ITCI/saurabh-pr-review-bypass\n")
        self.commit(repo, "chore: onboard codeowners with team owner")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Base CODEOWNERS bootstrap detected", report)

    def add_template_codeowners_bootstrap_files(
        self,
        repo: Path,
        *,
        codeowners: str = "* @SaurabhVermaIN\n",
        template: str | None = None,
    ) -> None:
        self.write(repo / ".github" / "CODEOWNERS", codeowners)
        self.write(repo / ".github" / "pull_request_template.md", template if template is not None else self.canonical_pr_template())

    def assert_template_codeowners_bootstrap_warning(self, report_json: dict, report: str) -> None:
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "WARNING")
        self.assertIn("Canonical CODEOWNERS and PR template bootstrap matched required Synergie governance fields", report)

    def test_template_codeowners_bootstrap_allows_first_governance_onboarding(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("template-codeowners-bootstrap")
        self.add_template_codeowners_bootstrap_files(repo)
        self.commit(repo, "chore: onboard governance template and codeowners")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertEqual(code, 0, report)
        self.assert_template_codeowners_bootstrap_warning(report_json, report)

    def test_template_codeowners_bootstrap_blocks_extra_file(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("template-codeowners-extra-file")
        self.add_template_codeowners_bootstrap_files(repo)
        self.write(repo / ".github" / "README.md", "extra governance file\n")
        self.commit(repo, "chore: onboard governance with extra file")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical CODEOWNERS and PR template bootstrap", report)

    def test_template_codeowners_bootstrap_blocks_missing_governance_owner(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("template-codeowners-missing-owner")
        self.add_template_codeowners_bootstrap_files(repo, codeowners=".github/** @Synergie-ITCI/application-team\n")
        self.commit(repo, "chore: onboard governance with wrong owner")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical CODEOWNERS and PR template bootstrap", report)

    def test_template_codeowners_bootstrap_blocks_altered_template(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("template-codeowners-altered-template")
        self.add_template_codeowners_bootstrap_files(repo, template=self.canonical_pr_template().replace("REMAINING_PR_COUNT: <number>\n", ""))
        self.commit(repo, "chore: onboard governance with incomplete template")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical CODEOWNERS and PR template bootstrap", report)

    def test_template_codeowners_bootstrap_blocks_template_deletion(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("template-codeowners-template-deletion", {".github/pull_request_template.md": self.canonical_pr_template()})
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        (repo / ".github" / "pull_request_template.md").unlink()
        self.git(repo, "add", "-A", ".")
        self.git(repo, "commit", "-q", "-m", "chore: delete template during bootstrap")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical CODEOWNERS and PR template bootstrap", report)

    def test_template_codeowners_bootstrap_blocks_template_symlink(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("template-codeowners-template-symlink")
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n")
        (repo / ".github" / "pull_request_template.md").symlink_to("../README.md")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: onboard governance with symlink template")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical CODEOWNERS and PR template bootstrap", report)

    def test_template_codeowners_bootstrap_no_longer_applies_after_base_codeowners_exists(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("template-codeowners-existing-base", {".github/CODEOWNERS": "* @SaurabhVermaIN\n"})
        self.add_template_codeowners_bootstrap_files(repo)
        self.write(repo / ".github" / "CODEOWNERS", "* @SaurabhVermaIN\n/docs/** @SaurabhVermaIN\n")
        self.commit(repo, "chore: modify codeowners and template after bootstrap")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertIn("CODEOWNERS changes are not allowed", report)
        self.assertNotIn("Canonical CODEOWNERS and PR template bootstrap", report)

    def test_fresh_onboarding_modified_caller_still_blocks(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-modified-caller")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template().replace("issues: write", "issues: read", 1))
        self.write(repo / ".github" / "pull_request_template.md", self.canonical_pr_template())
        self.commit(repo, "chore: onboard modified caller")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical fresh PR-QA onboarding", report)

    def test_fresh_onboarding_modified_pr_template_still_blocks(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-modified-template")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template())
        self.write(repo / ".github" / "pull_request_template.md", self.canonical_pr_template() + "\nExtra local section\n")
        self.commit(repo, "chore: onboard modified template")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical fresh PR-QA onboarding", report)

    def test_existing_bootstrap_path_modification_still_blocks(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-existing-path", {".github/workflows/pr-qa.yml": self.canonical_caller_template()})
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template() + "\n")
        self.commit(repo, "chore: modify existing caller")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertNotIn("Canonical fresh PR-QA onboarding", report)

    def test_fresh_onboarding_base_evidence_error_fails_closed(self) -> None:
        engine = load_engine_module()
        repo, _ = self.init_fresh_onboarding_repo("fresh-onboarding-base-error")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", self.canonical_caller_template())
        self.commit(repo, "chore: onboard central pr qa")
        ctx = engine.PRContext(
            repo=repo,
            config={"repository": {"protected_paths": [".github/**"]}},
            policy={},
            changed_files=[".github/workflows/pr-qa.yml"],
            base_ref="development",
            head_ref="chore/governance-onboarding",
        )

        results = engine.gate_protected_resources(ctx, {"base_sha": "0" * 40, "is_git_repo": True})

        self.assertEqual(results[0].status, "FAIL")
        self.assertIn("base-branch CODEOWNERS was not found", results[0].message)

    def test_non_bootstrap_protected_resource_without_codeowners_still_blocks(self) -> None:
        repo, base = self.init_fresh_onboarding_repo("fresh-onboarding-other-protected")
        self.write(repo / ".github" / "workflows" / "maintenance.yml", "name: maintenance\non: workflow_dispatch\njobs:\n  noop:\n    runs-on: ubuntu-latest\n    steps:\n      - run: true\n")
        self.commit(repo, "chore: add protected workflow")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True, base_ref="development", head_ref="chore/governance-onboarding")

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Protected Resources"], "FAIL")
        self.assertIn("Protected resources changed but base-branch CODEOWNERS was not found", report)

    # --- codeowners_blob_matches_target_branch adversarial tests ---

    def test_codeowners_blob_no_op_merge_passes(self) -> None:
        """PR that touches CODEOWNERS but leaves the merge-result identical to target should pass."""
        repo, base = self.init_repo("codeowners-blob-noop")
        # Branch modifies CODEOWNERS then reverts to exactly the base content.
        self.write(repo / ".github" / "CODEOWNERS", "* @synergie/security\n.github/** @synergie/devops\n")
        self.commit(repo, "chore: revert codeowners to base content")
        code, report = self.run_engine(repo, base, static_only=True)
        # The PR shows CODEOWNERS in diff (HEAD was touched) but blob equals base_sha blob after
        # revert, so it should not be treated as a protected-resource violation.
        self.assertEqual(code, 0, report)

    def test_codeowners_blob_attacker_modification_blocked(self) -> None:
        """PR that changes CODEOWNERS to attacker-controlled content must be blocked."""
        repo, base = self.init_repo("codeowners-blob-attack")
        self.write(repo / ".github" / "CODEOWNERS", "* @attacker\n")
        self.commit(repo, "chore: hostile codeowners takeover")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("CODEOWNERS changes are not allowed", report)

    def test_codeowners_blob_add_then_revert_within_branch_is_blocked(self) -> None:
        """A branch that modifies CODEOWNERS mid-PR but tip differs from base must be blocked.

        This covers the case where multiple commits touch CODEOWNERS: the net result at HEAD
        still differs from base, so protection must fire.
        """
        repo, base = self.init_repo("codeowners-blob-midpr-rebase")
        # Commit 1: add a comment line (still different from base content).
        self.write(repo / ".github" / "CODEOWNERS", "# extra comment\n* @synergie/security\n.github/** @synergie/devops\n")
        self.commit(repo, "chore: add comment to codeowners")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)

    def test_codeowners_blob_missing_base_sha_fails_closed(self) -> None:
        """If git_context provides no base_sha the function must fail closed (block)."""
        repo, base = self.init_repo("codeowners-blob-no-base")
        self.write(repo / ".github" / "CODEOWNERS", "* @attacker\n")
        self.commit(repo, "chore: hostile change")
        # Pass an invalid base SHA — engine should treat it as missing and block.
        code, report = self.run_engine(repo, "0000000000000000000000000000000000000000", static_only=True)
        self.assertNotEqual(code, 0)

    def test_codeowners_blob_subtle_whitespace_change_blocked(self) -> None:
        """A CODEOWNERS change that differs only in trailing whitespace must still be blocked."""
        repo, base = self.init_repo("codeowners-blob-whitespace")
        self.write(repo / ".github" / "CODEOWNERS", "* @synergie/security \n.github/** @synergie/devops\n")
        self.commit(repo, "chore: trailing whitespace in codeowners")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)

    def test_framework_profile_classifies_approved_regression_fixture(self) -> None:
        repo, base = self.init_repo("framework-fixture", profile="framework")
        self.write(repo / "tests" / "test_pr_qa_regressions.py", "TOKEN = 'ghp_abcdefghijklmnopqrstuvwxyz123456'\n")
        self.commit(repo, "test: add approved regression fixture")
        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)
        self.assertEqual(code, 0)
        self.assertNotIn("High-confidence secret indicators found", report)
        self.assertTrue(
            any(
                result["gate"] == "Secrets"
                and result["status"] == "PASS"
                and result["message"] == "Approved framework regression fixtures remain detectable and isolated."
                for result in report_json["results"]
            )
        )

    def test_framework_profile_classifies_gitleaks_fixture_manifest(self) -> None:
        repo, base = self.init_repo("framework-gitleaks-fixture", profile="framework")
        self.write(
            repo / ".gitleaks.toml",
            "regexes = [\n  '''Z2hwX2Zha2VmYWtlZmFrZWZha2VmYWtlZmFrZWZha2VmYWtl'''\n]\n",
        )
        self.commit(repo, "test: add approved fixture manifest")
        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)
        self.assertEqual(code, 0)
        self.assertNotIn("High-confidence secret indicators found", report)
        self.assertTrue(
            any(
                result["gate"] == "Secrets"
                and result["status"] == "PASS"
                and result["message"] == "Approved framework regression fixtures remain detectable and isolated."
                for result in report_json["results"]
            )
        )

    def test_application_profile_does_not_inherit_regression_fixture_allowance(self) -> None:
        repo, base = self.init_repo("application-fixture")
        self.write(repo / "tests" / "test_pr_qa_regressions.py", "TOKEN = 'ghp_abcdefghijklmnopqrstuvwxyz123456'\n")
        self.commit(repo, "test: add production token regression")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("High-confidence secret indicators found", report)
        self.assertIn("tests/test_pr_qa_regressions.py: GitHub token", report)

    def test_exact_inherited_fallback_secret_noise_warns_without_line_number_binding(self) -> None:
        repo, base = self.init_repo("inherited-fallback-secret-noise")
        self.write(
            repo / "application" / "controllers" / "training.php",
            "<?php\n$URL = base_url().'certificate.php?token='.urlencode($certificate['AccessToken']);\n",
        )
        self.commit(repo, "feat: historical runtime token link")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.write(
            repo / "application" / "controllers" / "training.php",
            "<?php\n// line moved during unrelated edit\n$URL = base_url().'certificate.php?token='.urlencode($certificate['AccessToken']);\n",
        )
        self.commit(repo, "feat: unrelated controller change")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING")
        self.assertIn("Historical inherited credential-shaped fallback findings", report)

    def test_exact_inherited_php_getenv_credentials_warn_without_secret_exposure(self) -> None:
        repo, base = self.init_repo("inherited-php-getenv-credentials")
        inherited = (
            '<?php\n'
            'CURLOPT_POSTFIELDS => "userId=".getenv("MYSCHOLAR_SMS_USER").'
            '"&password=".getenv("MYSCHOLAR_SMS_PASSWORD"),\n'
            '"apikey: ".getenv("MYSCHOLAR_SMS_API_KEY"),\n'
        )
        self.write(repo / "application" / "controllers" / "applicant.php", inherited)
        self.commit(repo, "feat: historical runtime SMS configuration")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.write(repo / "application" / "controllers" / "applicant.php", inherited + '// unrelated edit\n')
        self.commit(repo, "fix: unrelated controller change")
        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING")
        self.assertIn("Historical inherited credential-shaped fallback findings", report)

    def test_inherited_php_getenv_line_with_literal_secret_still_fails(self) -> None:
        repo, base = self.init_repo("inherited-php-getenv-with-literal")
        inherited = '<?php\n$password = "verylongsecret"; getenv("MYSCHOLAR_SMS_PASSWORD");\n'
        self.write(repo / "application" / "controllers" / "applicant.php", inherited)
        self.commit(repo, "feat: historical literal secret")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.write(repo / "application" / "controllers" / "applicant.php", inherited + '// unrelated edit\n')
        self.commit(repo, "fix: unrelated controller change")
        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("High-confidence secret indicators found", report)

    def test_new_or_modified_fallback_secret_literal_still_fails(self) -> None:
        repo, base = self.init_repo("new-fallback-secret-literal")
        self.write(repo / "application" / "controllers" / "training.php", "<?php\n$password = 'new-secret-value';\n")
        self.commit(repo, "feat: add literal credential")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("High-confidence secret indicators found", report)

    def test_modified_inherited_fallback_value_becomes_new_finding(self) -> None:
        repo, base = self.init_repo("modified-fallback-secret")
        self.write(repo / "application" / "controllers" / "training.php", "<?php\n$password = $runtime['AccessToken'];\n")
        self.commit(repo, "feat: historical runtime token reference")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.write(repo / "application" / "controllers" / "training.php", "<?php\n$password = 'changed-literal-secret';\n")
        self.commit(repo, "feat: modify token handling")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")

    def test_fake_env_looking_literal_secret_still_fails(self) -> None:
        repo, base = self.init_repo("fake-env-looking-secret")
        self.write(repo / "application" / "controllers" / "training.php", "<?php\n$password = \"env(API_KEY_SECRET)\";\n")
        self.commit(repo, "feat: fake env-looking literal")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")

    def test_runtime_env_reference_is_not_literal_secret_failure_when_inherited(self) -> None:
        repo, base = self.init_repo("runtime-env-reference")
        self.write(
            repo / "application" / "controllers" / "driver.php",
            "<?php\nCURLOPT_POSTFIELDS => \"userId=\".rawurlencode(env('SMS_GATEWAY_USER', '')).\"&password=\".rawurlencode(env('SMS_GATEWAY_PASSWORD', ''));\n",
        )
        self.commit(repo, "feat: historical runtime env sms gateway")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.write(
            repo / "application" / "controllers" / "driver.php",
            "<?php\n// unrelated edit\nCURLOPT_POSTFIELDS => \"userId=\".rawurlencode(env('SMS_GATEWAY_USER', '')).\"&password=\".rawurlencode(env('SMS_GATEWAY_PASSWORD', ''));\n",
        )
        self.commit(repo, "feat: unrelated driver edit")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "WARNING")

    def test_protective_truncate_event_only_for_reviewed_sql(self):
        engine = load_engine_module()
        repo, _ = self.init_repo("truncate-event")
        rel = "migrations/002_pg.sql"
        name = "Synergie-ITCI/procurement-tracker"
        # Synthetic fixture. Production trusts only the separately reviewed complete file digest.
        sql = ("ALTER TABLE inventory ENABLE ROW LEVEL SECURITY;\n"
               "CREATE TRIGGER guard BEFORE TRUNCATE ON inventory "
               "FOR EACH STATEMENT EXECUTE FUNCTION reject_clear();\n")
        self.write(repo / rel, sql)
        self.commit(repo, "test: protective trigger")
        head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        event = {"repository": {"full_name": name, "id": 1518745834}, "pull_request": {"head": {"sha": head}}}
        ctx = SimpleNamespace(repo=repo, event=event, changed_files=[rel])

        def classify(path=rel):
            return engine.classify_migration_risk(ctx, [path])

        self.assertEqual(classify()[0], [rel])
        with mock.patch.dict(os.environ, GITHUB_REPOSITORY=name), mock.patch.object(
            engine, "PROTECTIVE_SQL_SHA256", hashlib.sha256(sql.encode()).hexdigest(), create=True
        ):
            self.assertEqual(classify(), ([], [rel], []))
            for obj, field, bad in [(event["repository"], "id", 1), (event["repository"], "full_name", name + "2"),
                                    (event["pull_request"]["head"], "sha", "a" * 40),
                                    (os.environ, "GITHUB_REPOSITORY", name + "2")]:
                with self.subTest(field=field), mock.patch.dict(obj, {field: bad}):
                    self.assertEqual(classify()[0], [rel])
            other = "migrations/other.sql"
            self.write(repo / other, sql)
            self.assertEqual(classify(other)[0], [other])
            for statement in ("TRUNCATE inventory;", "TRUNCATE TABLE inventory;", "DELETE FROM inventory;",
                              "DROP TABLE inventory;", "DROP SCHEMA inventory;", "DROP DATABASE sample;",
                              "EXECUTE 'TRUN' || 'CATE inventory';", "/* harmless */ TrUnCaTe inventory;",
                              "SELECT 'TRUNCATE inventory';", "-- function up()\nSELECT 1;", "-- changed"):
                with self.subTest(statement=statement):
                    (repo / rel).write_text(sql + statement)
                    self.assertEqual(classify()[0], [rel])
            (repo / rel).write_bytes(sql.encode().replace(b"\n", b"\r\n"))
            self.assertEqual(classify()[0], [rel])
            (repo / rel).write_bytes(b"\xff")
            self.assertEqual(classify()[0], [rel])
            (repo / rel).write_text(sql)
            self.assertEqual(engine.classify_migration_risk(ctx, [rel, other]), ([other], [rel], []))
            self.assertEqual(engine.classify_migration_risk(ctx, [rel], {rel: sql})[0], [rel])
            (repo / rel).write_text(sql + "TRUNCATE inventory;")
            self.commit(repo, "test: changed committed SQL")
            event["pull_request"]["head"]["sha"] = self.git(repo, "rev-parse", "HEAD").stdout.strip()
            self.assertEqual(classify()[0], [rel])
            (repo / rel).write_text(sql)
            self.assertEqual(classify()[0], [rel])

    def test_destructive_sql_stays_critical_without_protective_event(self):
        engine = load_engine_module()
        repo, _ = self.init_repo("destructive-sql")
        rel = "migrations/ordinary.sql"
        ctx = SimpleNamespace(repo=repo, event={}, changed_files=[rel])
        for sql in ("TRUNCATE inventory;", "DELETE FROM inventory;", "DROP TABLE inventory;",
                    "DROP SCHEMA inventory;", "DROP DATABASE inventory;", "SELECT 1; TRUNCATE inventory;",
                    "EXECUTE 'TRUN' || 'CATE inventory';", "TrUnCaTe/**/TABLE inventory;"):
            with self.subTest(sql=sql):
                self.write(repo / rel, sql)
                self.assertEqual(engine.classify_migration_risk(ctx, [rel])[0], [rel])

    def test_obfuscated_destructive_migration_fails(self) -> None:
        repo, base = self.init_repo("migration")
        self.write(repo / "database" / "migrations" / "2026_01_01_000001_drop.php", "<?php\nDB::statement('DR' . 'OP TABLE users');\n")
        self.commit(repo, "feat: migration")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("CRITICAL migration risk", report)

    def test_laravel_down_only_destructive_migration_does_not_fail_forward_risk(self) -> None:
        repo, base = self.init_repo("laravel-down-only-migration")
        self.write(
            repo / "database" / "migrations" / "2026_01_01_000001_create_widgets.php",
            "<?php\n"
            "return new class {\n"
            "    public function up() { Schema::create('widgets', function ($table) {}); }\n"
            "    public function down() { Schema::dropIfExists('widgets'); }\n"
            "};\n",
        )
        self.commit(repo, "feat: add widget migration")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Migration Risk"], "WARNING")
        self.assertIn("LOW migration risk", report)
        self.assertNotIn("CRITICAL migration risk", report)

    def test_laravel_up_destructive_migration_still_fails(self) -> None:
        repo, base = self.init_repo("laravel-up-destructive-migration")
        self.write(
            repo / "database" / "migrations" / "2026_01_01_000001_drop_widgets.php",
            "<?php\n"
            "return new class {\n"
            "    public function up() { Schema::dropIfExists('widgets'); }\n"
            "    public function down() { Schema::create('widgets', function ($table) {}); }\n"
            "};\n",
        )
        self.commit(repo, "feat: add destructive migration")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Migration Risk"], "FAIL")
        self.assertIn("CRITICAL migration risk", report)

    def test_alembic_versions_are_counted_as_migrations(self) -> None:
        repo, base = self.init_repo("alembic-versions-migration")
        self.write(
            repo / "apps" / "api" / "alembic" / "versions" / "0083_export.py",
            "def upgrade():\n    op.create_check_constraint('ck_export', 'exports', 'enabled')\n",
        )
        self.commit(repo, "feat: add Alembic revision")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo, base, static_only=True
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["baseline_alignment"]["migration_count"], 1)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Migration Risk"], "WARNING")

    def test_unknown_executable_language_fails(self) -> None:
        repo, base = self.init_repo("unknown-exec")
        self.write(repo / "src" / "server.js", "module.exports = () => 1\n")
        self.commit(repo, "feat: unclassified js")
        code, report = self.run_engine(repo, base, static_only=True)
        self.assertNotEqual(code, 0)
        self.assertIn("Executable code changed without a supported technology adapter", report)

    def test_bounded_static_browser_assets_do_not_require_node_manifest(self) -> None:
        cases = [
            "assets/js/site.js",
            "public/js/app.js",
            "static/js/site.js",
            "resources/js/browser-only.js",
        ]
        for rel in cases:
            with self.subTest(rel=rel):
                repo, base = self.init_repo("static-browser-" + rel.replace("/", "-"))
                self.write(repo / rel, "window.__asset = true;\n")
                self.commit(repo, "feat: browser asset")

                code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

                self.assertEqual(code, 0, report)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Executable Classification"], "WARNING")

    def test_executable_javascript_outside_bounded_static_roots_still_fails(self) -> None:
        cases = [
            "scripts/deploy.js",
            "tools/migrate.js",
            "bin/task.js",
            "server/index.js",
            "my-assets/js/tool.js",
        ]
        for rel in cases:
            with self.subTest(rel=rel):
                repo, base = self.init_repo("exec-js-" + rel.replace("/", "-"))
                self.write(repo / rel, "require('fs').writeFileSync('/tmp/out', 'x');\n")
                self.commit(repo, "feat: executable js")

                code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

                self.assertNotEqual(code, 0)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Executable Classification"], "FAIL")
                self.assertIn("Executable code changed without a supported technology adapter", report)

    def test_malicious_install_hook_does_not_execute_when_static_fails(self) -> None:
        repo, base = self.init_repo("install-hook")
        self.write(repo / ".github" / "pr-qa.yml", "version: 1\ngates:\n  secrets: false\n")
        self.write(
            repo / "package.json",
            json.dumps({"scripts": {"preinstall": "touch SHOULD_NOT_EXIST", "test": "echo ok"}, "dependencies": {}}),
        )
        self.commit(repo, "chore: malicious hook")
        code, _ = self.run_engine(repo, base)
        self.assertNotEqual(code, 0)
        self.assertFalse((repo / "SHOULD_NOT_EXIST").exists())

    def test_workflow_only_pr_does_not_execute_unrelated_app_commands(self) -> None:
        composer_marker = self.tmp / "composer-was-run"
        fake_composer = self.bin / "composer"
        fake_composer.write_text(f"#!/usr/bin/env bash\ntouch {composer_marker}\nexit 42\n", encoding="utf-8")
        fake_composer.chmod(0o755)

        repo, base = self.init_repo("workflow-only-governance")
        self.write(repo / "composer.json", json.dumps({"require": {}, "scripts": {"test": "exit 42"}}))
        self.write(repo / "composer.lock", json.dumps({"packages": [], "packages-dev": []}))
        self.write(repo / ".github" / "workflows" / "existing.yml", "name: Existing\non: push\njobs:\n  noop:\n    runs-on: ubuntu-latest\n    steps:\n      - run: true\n")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", "chore: add app markers")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.write(repo / ".github" / "workflows" / "pr-qa.yml", "name: PR Quality Assurance\non: pull_request\njobs:\n  noop:\n    runs-on: ubuntu-latest\n    steps:\n      - run: true\n")
        self.commit(repo, "ci: add pr qa workflow")
        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base)

        self.assertEqual(code, 0, report)
        self.assertFalse(composer_marker.exists())
        self.assertTrue(
            any(
                result["gate"] == "Build"
                and result["technology"] == "PHP/Laravel"
                and result["status"] == "SKIP"
                and "No PHP/Laravel-relevant files changed" in result["message"]
                for result in report_json["results"]
            )
        )
        self.assertTrue(
            any(
                result["gate"] == "Build"
                and result["technology"] == "GitHub Actions"
                and result["status"] == "PASS"
                for result in report_json["results"]
            )
        )

    def test_framework_profile_allows_reviewed_governance_workflow_changes(self) -> None:
        repo, base = self.init_repo("framework-governance-workflow", profile="framework")
        self.write(
            repo / ".github" / "workflows" / "synergie-production-gate.yml",
            """
name: Synergie Production Gate
on:
  workflow_call:
jobs:
  production-policy:
    runs-on: ubuntu-latest
    steps:
      - run: echo production policy check
""",
        )
        self.commit(repo, "ci: add central production governance workflow")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertTrue(
            any(
                result["gate"] == "Deployment Risk"
                and result["status"] == "WARNING"
                and "Approved central governance workflow/template changes" in result["message"]
                for result in report_json["results"]
            )
        )

    def test_application_profile_does_not_inherit_framework_workflow_exemption(self) -> None:
        repo, base = self.init_repo("application-production-workflow")
        self.write(
            repo / ".github" / "workflows" / "production-deploy.yml",
            """
name: Production Deploy
on:
  workflow_dispatch:
jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - run: ssh deployer@production.example.invalid ./deploy-production.sh
""",
        )
        self.commit(repo, "ci: add production deploy workflow")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0, report)
        self.assertNotIn("Approved central governance workflow/template changes", report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "FAIL")

    def controlled_gate_d_workflow(
        self,
        *,
        actor: bool = True,
        rollback: bool = True,
        push_main: bool = False,
        static_creds: bool = False,
        arbitrary_ref: bool = False,
        runtime_certifier: bool = True,
        runtime_guard: bool = True,
        runtime_release: str = "runtime-certifier-action-v1",
        runtime_action: str = "Synergie-ITCI/.github/actions/runtime-certifier",
        runtime_kind: str = "php-fpm",
        runtime_version: str = "8.2",
        certifier_after_deploy: bool = False,
        remote_action: bool = False,
        remote_release: str = "pr-qa-v1-rc160",
    ) -> str:
        lines = [
            "name: Controlled Production Gate D",
            "on:",
            "  workflow_dispatch:",
            "    inputs:",
            "      operation:",
            "        required: true",
            "        type: string",
            "      deploy_ref:",
            "        required: true",
            "        type: string",
        ]

        if rollback:
            lines.extend([
                "      rollback_ref:",
                "        required: true",
                "        type: string",
            ])

        lines.extend([
            "      approval_reference:",
            "        required: true",
            "        type: string",
        ])

        if push_main:
            lines.extend([
                "  push:",
                "    branches:",
                "      - main",
            ])

        lines.extend([
            "permissions:",
            "  contents: read",
            "  id-token: write",
            "jobs:",
            "  deploy:",
            "    runs-on: ubuntu-latest",
            "    env:",
        ])

        if static_creds:
            lines.append(
                "      AWS_ACCESS_KEY_ID: ${{ secrets.PROD_AWS_ACCESS_KEY_ID }}"
            )

        lines.extend([
            "      APP_PATH: /srv/production-app",
            "    steps:",
            "      - uses: actions/checkout@v4",
            "      - name: Validate request",
            "        env:",
            "          DEPLOY_REF: ${{ inputs.deploy_ref }}",
            "          ROLLBACK_REF: ${{ inputs.rollback_ref }}",
            "          APPROVAL: ${{ inputs.approval_reference }}",
            "        run: |",
            "          set -euo pipefail",
        ])

        if actor:
            lines.append(
                '          test "${GITHUB_ACTOR}" = "ReleaseAuthority"'
            )

        lines.append(
            '          test -n "${APPROVAL}"'
        )

        if not arbitrary_ref:
            lines.extend([
                '          [[ "${DEPLOY_REF}" =~ ^[0-9a-f]{40}$ ]]',
                '          MAIN_SHA="$(git rev-parse HEAD)"',
                '          test "${DEPLOY_REF}" = "${MAIN_SHA}"',
            ])

        if rollback:
            lines.extend([
                '          [[ "${ROLLBACK_REF}" =~ ^[0-9a-f]{40}$ ]]',
                '          CURRENT_SHA="$(git rev-parse HEAD)"',
                '          test "$CURRENT_SHA" = "$ROLLBACK_REF"',
                '          git reset --hard "$ROLLBACK_REF"',
            ])

        lines.extend([
            "      - uses: aws-actions/configure-aws-credentials@v4",
            "        with:",
            "          role-to-assume: arn:aws:iam::123456789012:role/AppProductionDeployRole",
            "          aws-region: ap-south-1",
        ])

        runtime_lines = []
        if runtime_certifier:
            runtime_lines = [
                "      - name: Runtime Certifier",
                "        id: runtime",
                f"        uses: {runtime_action}@{runtime_release}",
                "        with:",
                "          instance-id: i-0123456789abcdef0",
                "          app-path: /srv/production-app",
                "          app-user: deploy",
                "          validation-url: https://example.invalid/health",
                "          deploy-ref: ${{ inputs.deploy_ref }}",
                "          rollback-ref: ${{ inputs.rollback_ref }}",
                f"          runtime-kind: {runtime_kind}",
                f'          runtime-version: "{runtime_version}"',
            ]

        if runtime_lines and not certifier_after_deploy:
            lines.extend(runtime_lines)

        lines.append(
            "      - name: Gate D via SSM"
        )

        if runtime_guard:
            lines.append(
                "        if: ${{ steps.runtime.outputs.deployment-required == 'true' }}"
            )

        if remote_action:
            lines.extend([
                f"        uses: Synergie-ITCI/.github/actions/ssm-artifact-promoter@{remote_release}",
                "        with:",
                "          expected-repository: Synergie-ITCI/example",
                "          expected-repository-id: \"123456789\"",
                "          expected-environment: production",
                "          aws-region: ap-south-1",
                "          ssm-instance-id: i-0123456789abcdef0",
                "          artifact-bucket: deploy-artifacts",
                "          artifact-key: example/${{ github.run_id }}/${{ inputs.deploy_ref }}/release.tgz",
                "          artifact-sha256: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
                "          remote-script-key: example/${{ github.run_id }}/${{ inputs.deploy_ref }}/remote-deploy.sh",
                "          remote-script-sha256: abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
                "          allowed-artifact-prefix: example/${{ github.run_id }}/${{ inputs.deploy_ref }}/",
                "          deploy-ref: ${{ inputs.deploy_ref }}",
                "          rollback-ref: ${{ inputs.rollback_ref }}",
                "          app-root: /srv/production-app",
                "          app-user: deploy",
                "          validation-url: https://example.invalid/health",
                "          api-health-url: https://example.invalid/api/health",
            ])
        else:
            lines.extend([
                "        run: |",
                "          aws ssm send-command --document-name AWS-RunShellScript --parameters commands='[\"sudo systemctl reload app\"]'",
            ])

        if runtime_lines and certifier_after_deploy:
            lines.extend(runtime_lines)

        return "\n".join(lines) + "\n"

    def jkcement_authorized_recovery_steps(self) -> list[dict[str, str]]:
        common = r'''set -euo pipefail
SCRIPT_B64="$(base64 -w0 control/.github/scripts/jkcement-legacy-production-bootstrap.sh)"
REMOTE_COMMAND="$(jq -nr --arg script "${SCRIPT_B64}" --arg root "${APP_ROOT}" --arg health "${HEALTH_URL}" --arg deploy "${DEPLOY_REF}" --arg baseline "${ROLLBACK_REF}" --arg run_id "${GITHUB_RUN_ID}" --arg run_attempt "${GITHUB_RUN_ATTEMPT}" '"tmp=$(mktemp /tmp/jkcement-legacy-gate-d.XXXXXX.sh); printf %s " + ($script|@sh) + " | base64 -d > $tmp; chmod 700 $tmp; APP_ROOT=" + ($root|@sh) + " HEALTH_URL=" + ($health|@sh) + " DEPLOY_REF=" + ($deploy|@sh) + " LEGACY_BASELINE_HASH=" + ($baseline|@sh) + " RUN_ID=" + ($run_id|@sh) + " RUN_ATTEMPT=" + ($run_attempt|@sh) + " PHASE=recover $tmp; rc=$?; rm -f $tmp; exit $rc"')"
PARAMETERS="$(mktemp)"
jq -n --arg command "${REMOTE_COMMAND}" '{commands:[$command]}' > "${PARAMETERS}"
COMMAND_ID="$(aws ssm send-command --instance-ids "${SSM_TARGET}" --document-name AWS-RunShellScript --comment "Preflight recovery for JK one-time Gate D" --parameters "file://${PARAMETERS}" --timeout-seconds 1800 --query Command.CommandId --output text)"
rm -f "${PARAMETERS}"
INVOCATION="$(control/.github/scripts/ssm-wait-terminal.sh "${COMMAND_ID}" "${SSM_TARGET}" 1800)"
OUTPUT="$(jq -r .StandardOutputContent <<<"${INVOCATION}")"
test "$(jq -r .Status <<<"${INVOCATION}")" = Success
grep -Eq '^RECOVERY=(PASS|NOT_REQUIRED|COMMITTED)$' <<<"${OUTPUT}"
grep -q '^WRITE_SERVICE_RESTORED=PASS$' <<<"${OUTPUT}"
printf '%s\n' "${OUTPUT}"'''
        forced = common.replace(
            'PHASE=recover $tmp',
            'FORCE_ROLLBACK=yes PHASE=recover $tmp',
        ).replace(
            'Preflight recovery for JK one-time Gate D',
            'Recover JK legacy service after incomplete Gate D',
        ).replace(
            "^RECOVERY=(PASS|NOT_REQUIRED|COMMITTED)$",
            "^RECOVERY=(PASS|NOT_REQUIRED)$",
        )
        return [
            {
                "name": "Recover an interrupted one-time cutover before certification",
                "if": "${{ inputs.operation == 'deploy' && inputs.rollback_kind == 'legacy-baseline' }}",
                "run": common,
            },
            {
                "name": "Recover legacy service after failed cutover or post-deploy certification",
                "if": "${{ always() && inputs.operation == 'deploy' && inputs.rollback_kind == 'legacy-baseline' && steps.legacy_deploy.outcome != 'skipped' && (steps.legacy_deploy.outcome != 'success' || steps.postdeploy_runtime_certifier.outcome != 'success') }}",
                "run": forced,
            },
        ]

    def jkcement_recovery_authorization_context(self, module):
        repo, _ = self.init_repo("jkcement-recovery-authorization")
        script = repo / ".github" / "scripts" / "jkcement-legacy-production-bootstrap.sh"
        self.write(script, "#!/usr/bin/env bash\nset -euo pipefail\n")
        workflow_text = "\n".join(
            [
                'test "${DEPLOY_REF}" = "${LEGACY_MIGRATION_DEPLOY_SHA}"',
                'test "${ROLLBACK_REF}" = "${LEGACY_BASELINE_HASH}"',
            ]
        )
        parsed = {
            "env": {
                "SSM_TARGET": "mi-04a256fa549e372a8",
                "LEGACY_MIGRATION_DEPLOY_SHA": "d5871e45fc010b1a2413a176f062fc32c6318e99",
                "LEGACY_BASELINE_HASH": "50fdf0aba94f2d0c9cffa6e9647b85ba8e6a8efb337236a87b8f75c5bc297775",
            },
            "jobs": {"gate-d": {"steps": self.jkcement_authorized_recovery_steps()}},
        }
        ctx = module.PRContext(repo=repo, config={}, policy={}, changed_files=[])
        return ctx, parsed, workflow_text, hashlib.sha256(script.read_bytes()).hexdigest()

    def test_jkcement_exact_legacy_recovery_ssm_steps_are_authorized(self) -> None:
        module = load_engine_module()
        ctx, parsed, workflow_text, script_hash = self.jkcement_recovery_authorization_context(module)
        job = parsed["jobs"]["gate-d"]
        env = {
            "GITHUB_REPOSITORY": "Synergie-ITCI/jkcementypsscholarship",
            "GITHUB_WORKSPACE": str(ctx.repo),
        }
        with mock.patch.dict(os.environ, env), mock.patch.dict(
            module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION,
            {
                "workflow_sha256": hashlib.sha256(workflow_text.encode()).hexdigest(),
                "recovery_script_sha256": script_hash,
                "expires_at": "2999-01-01T00:00:00Z",
            },
        ):
            for step in job["steps"]:
                self.assertTrue(
                    module.is_authorized_jkcement_legacy_recovery_step(
                        ctx,
                        ".github/workflows/production-deploy.yml",
                        parsed,
                        job,
                        step,
                        workflow_text,
                    ),
                    step["name"],
                )

    def test_jkcement_env_bootstrap_authorization_is_exact_and_fail_closed(self) -> None:
        module = load_engine_module()
        repo, _ = self.init_repo("jkcement-env-bootstrap-authorization")
        workflow = repo / ".github/workflows/production-env-bootstrap.yml"
        text = """name: Exact JK bootstrap
on:
  workflow_dispatch:
permissions:
  id-token: write
env:
  AWS_ROLE_ARN: arn:aws:iam::918870682888:role/SynergieJkCementProductionDeployRole
  SSM_TARGET: mi-04a256fa549e372a8
jobs:
  bootstrap:
    environment: production
    steps:
      - run: test "${GITHUB_ACTOR}" = SaurabhVermaIN
      - run: test "${GITHUB_REF}" = refs/heads/main
      - uses: aws-actions/configure-aws-credentials@v4
        with:
          role-to-assume: arn:aws:iam::918870682888:role/SynergieJkCementProductionDeployRole
      - run: aws ssm send-command --instance-ids mi-04a256fa549e372a8 --document-name AWS-RunShellScript
"""
        self.write(workflow, text)
        self.commit(repo, "ci: exact bootstrap")
        head_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        event = {"pull_request": {"number": 90, "head": {"sha": head_sha}}}
        ctx = module.PRContext(
            repo=repo,
            config={},
            policy={},
            changed_files=[workflow.relative_to(repo).as_posix()],
            base_ref="development",
            head_ref="feature/governed-env-bootstrap",
            event=event,
        )
        env = {"GITHUB_REPOSITORY": "Synergie-ITCI/jkcementypsscholarship", "GITHUB_WORKSPACE": str(repo)}
        exact = {
            "head_sha": head_sha,
            "workflow_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "expires_at": "2999-01-01T00:00:00Z",
        }
        with mock.patch.dict(os.environ, env), mock.patch.dict(module.JKCEMENT_ENV_BOOTSTRAP_AUTHORIZATION, exact):
            self.assertTrue(module.is_authorized_jkcement_env_bootstrap_workflow(ctx, workflow.relative_to(repo).as_posix(), text))
            self.assertFalse(module.is_authorized_jkcement_env_bootstrap_workflow(ctx, workflow.relative_to(repo).as_posix(), text + "# drift\n"))
            outside_main = text.replace('      - run: test "${GITHUB_REF}" = refs/heads/main\n', "")
            with mock.patch.dict(
                module.JKCEMENT_ENV_BOOTSTRAP_AUTHORIZATION,
                {"workflow_sha256": hashlib.sha256(outside_main.encode()).hexdigest()},
            ):
                self.assertFalse(
                    module.is_authorized_jkcement_env_bootstrap_workflow(
                        ctx,
                        workflow.relative_to(repo).as_posix(),
                        outside_main,
                    )
                )
            ctx.event["pull_request"]["head"]["sha"] = "0" * 40
            self.assertFalse(module.is_authorized_jkcement_env_bootstrap_workflow(ctx, workflow.relative_to(repo).as_posix(), text))

    def test_jkcement_env_bootstrap_accepts_exact_canonical_descendant_only(self) -> None:
        module = load_engine_module()
        repo, _ = self.init_repo("jkcement-env-bootstrap-promotion")
        workflow = repo / ".github/workflows/production-env-bootstrap.yml"
        text = """name: Exact JK bootstrap
on:
  workflow_dispatch:
permissions:
  id-token: write
env:
  AWS_ROLE_ARN: arn:aws:iam::918870682888:role/SynergieJkCementProductionDeployRole
  SSM_TARGET: mi-04a256fa549e372a8
jobs:
  bootstrap:
    environment: production
    steps:
      - run: test "${GITHUB_ACTOR}" = SaurabhVermaIN
      - run: test "${GITHUB_REF}" = refs/heads/main
      - uses: aws-actions/configure-aws-credentials@v4
        with:
          role-to-assume: arn:aws:iam::918870682888:role/SynergieJkCementProductionDeployRole
      - run: aws ssm send-command --instance-ids mi-04a256fa549e372a8 --document-name AWS-RunShellScript
"""
        self.write(workflow, text)
        self.commit(repo, "ci: reviewed bootstrap")
        approved_head = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "commit", "--allow-empty", "-q", "-m", "Merge governed PR 90")
        ctx = module.PRContext(
            repo=repo,
            config={},
            policy={},
            changed_files=[workflow.relative_to(repo).as_posix()],
            base_ref="staging",
            head_ref="development",
        )
        env = {"GITHUB_REPOSITORY": "Synergie-ITCI/jkcementypsscholarship", "GITHUB_WORKSPACE": str(repo)}
        exact = {
            "head_sha": approved_head,
            "workflow_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "expires_at": "2999-01-01T00:00:00Z",
        }
        relative = workflow.relative_to(repo).as_posix()
        with mock.patch.dict(os.environ, env), mock.patch.dict(module.JKCEMENT_ENV_BOOTSTRAP_AUTHORIZATION, exact):
            self.assertTrue(module.workflow_dispatch_only(module.parse_workflow_yaml(text), text))
            self.assertTrue(module.workflow_has_actor_restriction(text))
            self.assertTrue(module.workflow_uses_oidc(module.parse_workflow_yaml(text), text))
            self.assertTrue(module.workflow_uses_controlled_remote_execution(text))
            self.assertTrue(module.is_authorized_jkcement_env_bootstrap_workflow(ctx, relative, text))
            ctx.head_ref = "feature/unapproved"
            self.assertFalse(module.is_authorized_jkcement_env_bootstrap_workflow(ctx, relative, text))
            ctx.head_ref = "development"
            with mock.patch.dict(module.JKCEMENT_ENV_BOOTSTRAP_AUTHORIZATION, {"expires_at": "2000-01-01T00:00:00Z"}):
                self.assertFalse(module.is_authorized_jkcement_env_bootstrap_workflow(ctx, relative, text))

    def test_jkcement_env_bootstrap_authorization_does_not_change_gate_d_authorization(self) -> None:
        module = load_engine_module()
        authorization = module.JKCEMENT_ENV_BOOTSTRAP_AUTHORIZATION
        self.assertEqual(authorization["repository"], "Synergie-ITCI/jkcementypsscholarship")
        self.assertEqual(authorization["pr_number"], 90)
        self.assertEqual(
            authorization["promotion_edges"],
            {
                ("development", "feature/governed-env-bootstrap"),
                ("staging", "development"),
                ("main", "staging"),
            },
        )
        self.assertRegex(authorization["head_sha"], r"^[0-9a-f]{40}$")
        self.assertRegex(authorization["workflow_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(authorization["environment"], "production")
        self.assertEqual(authorization["actor"], "SaurabhVermaIN")
        self.assertEqual(authorization["instance_id"], "mi-04a256fa549e372a8")
        self.assertEqual(
            module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION["workflow_sha256"],
            "7b4b0528d83ac68fa7673c35efd4bb3e21939ec960fa4ab4f1ba6243fe0a551b",
        )

    def test_jkcement_recovery_authorization_expiry_and_content_remain_fail_closed(self) -> None:
        module = load_engine_module()
        ctx, parsed, workflow_text, script_hash = self.jkcement_recovery_authorization_context(module)
        job = parsed["jobs"]["gate-d"]
        expiry = module.datetime.fromisoformat(
            module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION["expires_at"].replace("Z", "+00:00")
        )
        env = {"GITHUB_REPOSITORY": "Synergie-ITCI/jkcementypsscholarship", "GITHUB_WORKSPACE": str(ctx.repo)}
        with mock.patch.dict(os.environ, env), mock.patch.dict(
            module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION,
            {
                "workflow_sha256": hashlib.sha256(workflow_text.encode()).hexdigest(),
                "recovery_script_sha256": script_hash,
            },
        ), mock.patch.object(module, "datetime", wraps=module.datetime) as clock:
            for current_time, accepted in (
                (expiry.replace(day=expiry.day - 1), True),
                (expiry, True),
                (expiry.replace(second=1), False),
            ):
                clock.now.return_value = current_time
                for step in job["steps"]:
                    self.assertEqual(
                        module.is_authorized_jkcement_legacy_recovery_step(
                            ctx, ".github/workflows/production-deploy.yml", parsed, job, step, workflow_text
                        ),
                        accepted,
                    )
            clock.now.return_value = expiry
            script = ctx.repo / module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION["recovery_script"]
            script.write_bytes(script.read_bytes() + b"# changed artifact\n")
            for step in job["steps"]:
                self.assertFalse(
                    module.is_authorized_jkcement_legacy_recovery_step(
                        ctx, ".github/workflows/production-deploy.yml", parsed, job, step, workflow_text
                    )
                )

    def test_jkcement_recovery_authorization_rejects_forward_deploy(self) -> None:
        module = load_engine_module()
        ctx, parsed, workflow_text, script_hash = self.jkcement_recovery_authorization_context(module)
        job = parsed["jobs"]["gate-d"]
        step = dict(job["steps"][0])
        step["run"] = step["run"].replace("PHASE=recover", "PHASE=deploy")
        env = {"GITHUB_REPOSITORY": "Synergie-ITCI/jkcementypsscholarship", "GITHUB_WORKSPACE": str(ctx.repo)}
        with mock.patch.dict(os.environ, env), mock.patch.dict(
            module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION,
            {
                "workflow_sha256": hashlib.sha256(workflow_text.encode()).hexdigest(),
                "recovery_script_sha256": script_hash,
                "expires_at": "2999-01-01T00:00:00Z",
            },
        ):
            self.assertFalse(
                module.is_authorized_jkcement_legacy_recovery_step(
                    ctx, ".github/workflows/production-deploy.yml", parsed, job, step, workflow_text
                )
            )

    def test_jkcement_recovery_authorization_rejects_other_target_or_document(self) -> None:
        module = load_engine_module()
        ctx, parsed, workflow_text, script_hash = self.jkcement_recovery_authorization_context(module)
        job = parsed["jobs"]["gate-d"]
        env = {"GITHUB_REPOSITORY": "Synergie-ITCI/jkcementypsscholarship", "GITHUB_WORKSPACE": str(ctx.repo)}
        with mock.patch.dict(os.environ, env), mock.patch.dict(
            module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION,
            {
                "workflow_sha256": hashlib.sha256(workflow_text.encode()).hexdigest(),
                "recovery_script_sha256": script_hash,
                "expires_at": "2999-01-01T00:00:00Z",
            },
        ):
            parsed["env"]["SSM_TARGET"] = "mi-00000000000000000"
            self.assertFalse(
                module.is_authorized_jkcement_legacy_recovery_step(
                    ctx, ".github/workflows/production-deploy.yml", parsed, job, job["steps"][0], workflow_text
                )
            )
            parsed["env"]["SSM_TARGET"] = "mi-04a256fa549e372a8"
            wrong_document = dict(job["steps"][0])
            wrong_document["run"] = wrong_document["run"].replace("AWS-RunShellScript", "AWS-RunPowerShellScript")
            self.assertFalse(
                module.is_authorized_jkcement_legacy_recovery_step(
                    ctx, ".github/workflows/production-deploy.yml", parsed, job, wrong_document, workflow_text
                )
            )
            self.assertFalse(
                module.is_authorized_jkcement_legacy_recovery_step(
                    ctx, ".github/workflows/other.yml", parsed, job, job["steps"][0], workflow_text
                )
            )
            with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "Synergie-ITCI/other"}):
                self.assertFalse(
                    module.is_authorized_jkcement_legacy_recovery_step(
                        ctx,
                        ".github/workflows/production-deploy.yml",
                        parsed,
                        job,
                        job["steps"][0],
                        workflow_text,
                    )
                )

    def test_jkcement_recovery_authorization_rejects_arbitrary_ssm(self) -> None:
        module = load_engine_module()
        ctx, parsed, workflow_text, script_hash = self.jkcement_recovery_authorization_context(module)
        job = parsed["jobs"]["gate-d"]
        arbitrary = dict(job["steps"][0])
        arbitrary["run"] = (
            'aws ssm send-command --instance-ids "${SSM_TARGET}" '
            '--document-name AWS-RunShellScript --parameters commands="${{ inputs.command }}"'
        )
        env = {"GITHUB_REPOSITORY": "Synergie-ITCI/jkcementypsscholarship", "GITHUB_WORKSPACE": str(ctx.repo)}
        with mock.patch.dict(os.environ, env), mock.patch.dict(
            module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION,
            {
                "workflow_sha256": hashlib.sha256(workflow_text.encode()).hexdigest(),
                "recovery_script_sha256": script_hash,
                "expires_at": "2999-01-01T00:00:00Z",
            },
        ):
            self.assertFalse(
                module.is_authorized_jkcement_legacy_recovery_step(
                    ctx, ".github/workflows/production-deploy.yml", parsed, job, arbitrary, workflow_text
                )
            )

    def test_jkcement_recovery_authorization_rejects_workflow_context_changes(self) -> None:
        module = load_engine_module()
        ctx, parsed, workflow_text, script_hash = self.jkcement_recovery_authorization_context(module)
        job = parsed["jobs"]["gate-d"]
        env = {"GITHUB_REPOSITORY": "Synergie-ITCI/jkcementypsscholarship", "GITHUB_WORKSPACE": str(ctx.repo)}
        authorization = {
            "workflow_sha256": hashlib.sha256(workflow_text.encode()).hexdigest(),
            "recovery_script_sha256": script_hash,
            "expires_at": "2999-01-01T00:00:00Z",
        }
        changed_workflows = [
            workflow_text.replace(
                'test "${DEPLOY_REF}" = "${LEGACY_MIGRATION_DEPLOY_SHA}"',
                'true # test "${DEPLOY_REF}" = "${LEGACY_MIGRATION_DEPLOY_SHA}"',
            ),
            workflow_text + "\n# duplicate recovery step",
            workflow_text + "\n# alternate job placement",
        ]
        with mock.patch.dict(os.environ, env), mock.patch.dict(
            module.JKCEMENT_LEGACY_RECOVERY_AUTHORIZATION,
            authorization,
        ):
            for changed_workflow in changed_workflows:
                self.assertFalse(
                    module.is_authorized_jkcement_legacy_recovery_step(
                        ctx,
                        ".github/workflows/production-deploy.yml",
                        parsed,
                        job,
                        job["steps"][0],
                        changed_workflow,
                    )
                )

    def test_controlled_manual_gate_d_safe_shape_warns_without_phase1_failure(self) -> None:
        repo, base = self.init_repo("controlled-gate-d")
        self.write(repo / ".github" / "workflows" / "production-deploy.yml", self.controlled_gate_d_workflow())
        self.commit(repo, "ci: add controlled gate d")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
        self.assertIn("CONTROLLED_PRODUCTION_GATE_D", report)

    def test_controlled_gate_d_accepts_approved_runtime_certifier_releases(self) -> None:
        for release in (
            "runtime-certifier-action-v1",
            "runtime-certifier-action-v1.1",
            "runtime-certifier-action-v1.2",
            "runtime-certifier-action-v1.3",
            "runtime-certifier-action-v1.4",
            "runtime-certifier-action-v1.5",
            "runtime-certifier-action-v1.6",
            "runtime-certifier-action-v1.8",
            "runtime-certifier-action-v1.9",
            "runtime-certifier-action-v1.11",
        ):
            with self.subTest(release=release):
                repo, base = self.init_repo("approved-gate-d-" + release.replace(".", "-"))
                self.write(
                    repo / ".github" / "workflows" / "production-deploy.yml",
                    self.controlled_gate_d_workflow(runtime_release=release),
                )
                self.commit(repo, "ci: add controlled gate d")

                code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

                self.assertEqual(code, 0, report)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
                self.assertIn("CONTROLLED_PRODUCTION_GATE_D", report)

    def test_lightsail_gate_d_requires_runtime_and_recovery_evidence(self) -> None:
        engine = load_engine_module()
        fixture = ROOT / "tests" / "fixtures" / "lightsail_gate_d"
        repo = self.tmp / "lightsail"
        script = repo / "operations" / "production-deploy" / "lightsail-deploy"
        script.parent.mkdir(parents=True)
        script.write_text((fixture / "host-script").read_text(encoding="utf-8"), encoding="utf-8")
        workflow = (fixture / "production-deploy.yml").read_text(encoding="utf-8")
        ctx = SimpleNamespace(repo=repo)
        path = ".github/workflows/production-deploy.yml"

        def accepted(text: str) -> bool:
            return bool(engine.controlled_lightsail_gate_d_workflow_details(ctx, path, text))

        self.assertTrue(accepted(workflow))
        for name, before, after in (
            ("owner authorization", 'test -n "${APPROVAL_REFERENCE}"', ":"),
            ("exact source", 'test "${DEPLOY_REF}" = "$(git rev-parse HEAD)"', ":"),
            ("target identity", "--instance-name sample-lightsail", "--instance-name another-host"),
            ("host key", "StrictHostKeyChecking=yes", "StrictHostKeyChecking=no"),
            ("port closure", "close-instance-public-ports", "get-instance-port-states"),
            ("public health", "          curl --fail --silent", "          curl --silent"),
        ):
            with self.subTest(name=name):
                self.assertFalse(accepted(workflow.replace(before, after, 1)))
        original = script.read_text(encoding="utf-8")
        for name, marker in (
            ("backup verification", "sha256sum -c"),
            ("running image", "docker inspect -f '{{.Image}}'"),
            ("database revision", "DATABASE_REVISION_AFTER="),
        ):
            with self.subTest(name=name):
                script.write_text(original.replace(marker, "removed", 1), encoding="utf-8")
                self.assertFalse(accepted(workflow))
        script.write_text(original, encoding="utf-8")
        self.assertTrue(accepted(workflow))

    def test_central_pr_qa_can_be_required_as_an_immutable_workflow(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pr-qa.yml").read_text(encoding="utf-8")
        self.assertIn("  workflow_call:", workflow)
        self.assertIn("  pull_request:\n    branches: [__synergie_required_workflow_only__]", workflow)

    def test_controlled_gate_d_rejects_unapproved_runtime_certifier_actions(self) -> None:
        cases = {
            "future-runtime-release": {"runtime_release": "runtime-certifier-action-v1.10"},
            "mutable-runtime-release": {"runtime_release": "main"},
            "wrong-action": {
                "runtime_action": "ExampleOrg/.github/actions/runtime-certifier",
                "runtime_release": "runtime-certifier-action-v1.1",
            },
        }
        for name, kwargs in cases.items():
            with self.subTest(name=name):
                repo, base = self.init_repo("unapproved-gate-d-" + name)
                self.write(
                    repo / ".github" / "workflows" / "production-deploy.yml",
                    self.controlled_gate_d_workflow(**kwargs),
                )
                self.commit(repo, "ci: add unsafe gate d")

                code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

                self.assertNotEqual(code, 0, report)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "FAIL")

    def test_controlled_gate_d_accepts_static_vite_apache_runtime_certifier(self) -> None:
        repo, base = self.init_repo("approved-static-vite-apache-gate-d")
        self.write(
            repo / ".github" / "workflows" / "production-deploy.yml",
            self.controlled_gate_d_workflow(
                runtime_release="runtime-certifier-action-v1.2",
                runtime_kind="static-vite-apache",
                runtime_version="vite",
            ),
        )
        self.commit(repo, "ci: add controlled static gate d")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
        self.assertIn("CONTROLLED_PRODUCTION_GATE_D", report)

    def test_controlled_gate_d_accepts_approved_ssm_artifact_promoter_action(self) -> None:
        repo, base = self.init_repo("approved-ssm-artifact-promoter-gate-d")
        self.write(
            repo / ".github" / "workflows" / "production-deploy.yml",
            self.controlled_gate_d_workflow(remote_action=True),
        )
        self.commit(repo, "ci: add controlled central action gate d")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
        self.assertIn("CONTROLLED_PRODUCTION_GATE_D", report)

    def test_fallback_parser_preserves_controlled_gate_d_steps(self) -> None:
        engine = load_engine_module()
        parsed = engine.parse_simple_yaml(self.controlled_gate_d_workflow())

        steps = parsed["jobs"]["deploy"]["steps"]

        self.assertEqual(len(steps), 5)
        self.assertEqual(steps[0]["uses"], "actions/checkout@v4")
        self.assertEqual(steps[1]["name"], "Validate request")
        self.assertEqual(steps[2]["uses"], "aws-actions/configure-aws-credentials@v4")
        self.assertEqual(steps[3]["name"], "Runtime Certifier")
        self.assertEqual(steps[3]["id"], "runtime")
        self.assertEqual(
            steps[3]["uses"],
            "Synergie-ITCI/.github/actions/runtime-certifier@runtime-certifier-action-v1",
        )
        self.assertEqual(steps[4]["name"], "Gate D via SSM")
        self.assertEqual(
            steps[4]["if"],
            "${{ steps.runtime.outputs.deployment-required == 'true' }}",
        )

    def test_controlled_gate_d_missing_mandatory_conditions_fails(self) -> None:
        cases = {
            "without-actor": {"actor": False},
            "without-rollback": {"rollback": False},
            "with-push-main": {"push_main": True},
            "with-static-creds": {"static_creds": True},
            "arbitrary-ref": {"arbitrary_ref": True},
            "without-runtime-certifier": {"runtime_certifier": False},
            "without-runtime-guard": {"runtime_guard": False},
            "mutable-runtime-release": {"runtime_release": "main"},
            "mutable-remote-release": {"remote_action": True, "remote_release": "main"},
            "certifier-after-deploy": {"certifier_after_deploy": True},
        }
        for name, kwargs in cases.items():
            with self.subTest(name=name):
                repo, base = self.init_repo("unsafe-gate-d-" + name)
                self.write(repo / ".github" / "workflows" / "production-deploy.yml", self.controlled_gate_d_workflow(**kwargs))
                self.commit(repo, "ci: add unsafe gate d")

                code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

                self.assertNotEqual(code, 0, report)
                self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "FAIL")

    def test_staging_only_ssh_workflow_warns_without_production_block(self) -> None:
        repo, base = self.init_repo("staging-only-ssh")
        self.write(
            repo / ".github" / "workflows" / "deploy.yml",
            """name: Deploy Staging
on:
  push:
    branches:
      - staging
jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: webfactory/ssh-agent@v0.10.0
        with:
          ssh-private-key: ${{ secrets.STAGING_SSH_PRIVATE_KEY }}
      - run: ssh deployer@staging.example.invalid 'cd /srv/staging-app && git merge --ff-only FETCH_HEAD'
""",
        )
        self.commit(repo, "ci: add staging deploy")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING")
        self.assertIn("STAGING_ONLY_DEPLOYMENT", report)

    @staticmethod
    def manual_uat_workflow() -> str:
        return """name: Deploy UAT
on:
  workflow_dispatch:
permissions:
  contents: read
jobs:
  deploy:
    if: github.ref == 'refs/heads/main'
    runs-on: [self-hosted, Linux, X64, team-uat]
    environment: staging
    timeout-minutes: 45
    env:
      APP_ROOT: /opt/team-app
      ENV_FILE: /opt/team-app/shared/.env.staging
      COMPOSE_PROJECT: team-app
      COMPOSE_FILE: docker-compose.production.yml
      LOCAL_URL: http://127.0.0.1:8083
      NGINX_HTTP_PORT: "8083"
      UAT_NGINX_BASIC_AUTH_PASSWORD: ${{ secrets.UAT_NGINX_BASIC_AUTH_PASSWORD }}
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.sha }}
          persist-credentials: false
      - run: |
          set -euo pipefail
          test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
          release_id="${GITHUB_SHA}-${GITHUB_RUN_ID}"
          new_release_dir="$APP_ROOT/releases/$release_id"
          previous_release="$(readlink -f "$APP_ROOT/current" || true)"
          case "$previous_release" in
            ""|"$APP_ROOT/releases/"*) ;;
            *) exit 1 ;;
          esac
          rollback() {
            ln -sfn "$previous_release" "$APP_ROOT/current"
            PRODUCTION_ENV_FILE="$ENV_FILE" docker compose -p "$COMPOSE_PROJECT" -f "$COMPOSE_FILE" up -d --build
          }
          trap rollback ERR
          PRODUCTION_ENV_FILE="$ENV_FILE" docker compose -p "$COMPOSE_PROJECT" -f "$COMPOSE_FILE" up -d --build
          pg_dump -Fc > "$APP_ROOT/shared/backups/$release_id.dump"
          pg_restore -l "$APP_ROOT/shared/backups/$release_id.dump"
          alembic upgrade head
      - run: |
          set -euo pipefail
          rollback() {
            case "${PREVIOUS_RELEASE:-}" in
              ""|"$APP_ROOT/releases/"*) ;;
              *) exit 1 ;;
            esac
            ln -sfn "$PREVIOUS_RELEASE" "$APP_ROOT/current"
          }
          trap rollback ERR
          expect_status "nginx health" "200" "$LOCAL_URL/nginx-health"
"""

    def test_manual_uat_contract_accepts_bounded_local_deployment(self) -> None:
        engine = load_engine_module()
        path = ".github/workflows/deploy-uat.yml"
        text = self.manual_uat_workflow()
        self.assertIn("MANUAL_UAT_DEPLOYMENT", " ".join(engine.manual_uat_workflow_details(path, text)))
        repo, base = self.init_repo("manual-uat-contract")
        self.write(repo / path, text)
        self.commit(repo, "ci: add bounded manual UAT deploy")
        _, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "WARNING", report)

    def test_manual_uat_contract_rejects_unsafe_variants(self) -> None:
        engine = load_engine_module()
        path = ".github/workflows/deploy-uat.yml"
        original = self.manual_uat_workflow()
        variants = {
            "automatic-main": original.replace("  workflow_dispatch:", "  push:\n    branches: [main]"),
            "unrestricted-branch": original.replace("    if: github.ref == 'refs/heads/main'\n", ""),
            "unbound-environment": original.replace("    environment: staging\n", ""),
            "production-secret": original.replace("secrets.UAT_NGINX_BASIC_AUTH_PASSWORD", "secrets.PROD_DATABASE_PASSWORD"),
            "production-destination": original.replace("/opt/team-app", "/opt/production-app"),
            "remote-mutation": original.replace("          alembic upgrade head", "          ssh deploy@production.example.invalid true\n          alembic upgrade head"),
            "external-http": original.replace("          alembic upgrade head", "          curl https://external.example.invalid/act\n          alembic upgrade head"),
            "other-docker-project": original.replace("          alembic upgrade head", "          docker stop other-app\n          alembic upgrade head"),
            "unbound-compose-project": original.replace('-p "$COMPOSE_PROJECT"', '-p other-app'),
            "unverified-artifact": original.replace('          test "$(git rev-parse HEAD)" = "$GITHUB_SHA"\n', ""),
            "missing-backup": original.replace("          pg_dump -Fc >", "          printf backup >"),
            "backup-after-migration": original.replace(
                '          pg_dump -Fc > "$APP_ROOT/shared/backups/$release_id.dump"\n', ""
            ).replace("          alembic upgrade head", '          alembic upgrade head\n          pg_dump -Fc > "$APP_ROOT/shared/backups/$release_id.dump"'),
            "missing-rollback": original.replace("          trap rollback ERR", "          true"),
            "credential-persistence": original.replace("persist-credentials: false", "persist-credentials: true"),
        }
        for name, text in variants.items():
            with self.subTest(name=name):
                self.assertEqual(engine.manual_uat_workflow_details(path, text), [])
        production = original.replace("LOCAL_URL: http://127.0.0.1:8083", "LOCAL_URL: https://production.example.invalid")
        self.assertTrue(engine.workflow_has_production_intent(engine.parse_workflow_yaml(production), production))
        self.assertEqual(engine.manual_uat_workflow_details(path, production), [])

    def test_staging_workflow_with_hidden_production_target_fails(self) -> None:
        repo, base = self.init_repo("staging-hidden-production")
        self.write(
            repo / ".github" / "workflows" / "deploy.yml",
            """name: Deploy Staging
on:
  push:
    branches:
      - staging
jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - run: ssh deployer@staging.example.invalid 'if [ "$BRANCH" = main ]; then cd /srv/production-app; fi'
""",
        )
        self.commit(repo, "ci: add staging deploy with hidden production")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Deployment Risk"], "FAIL")

    def test_canonical_staging_to_main_deployment_risk_uses_final_tree_equivalence(self) -> None:
        repo, base = self.init_repo("canonical-promotion-final-tree-equivalent")
        workflow = "name: Deploy\non: workflow_dispatch\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo production review only\n"

        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / ".github" / "workflows" / "deploy.yml", workflow)
        self.commit(repo, "ci: add reviewed deployment workflow")
        main_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-B", "staging", base)
        self.write(repo / ".github" / "workflows" / "deploy.yml", workflow)
        self.commit(repo, "ci: add staging deployment workflow")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            main_sha,
            static_only=True,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
        )

        self.assertEqual(code, 0, report)
        self.assertTrue(
            any(
                result["gate"] == "Deployment Risk"
                and result["status"] == "PASS"
                and "final-tree changes" in result["message"]
                for result in report_json["results"]
            ),
            report,
        )

    def test_canonical_staging_to_main_uses_current_base_when_event_sha_is_stale(self) -> None:
        repo, base = self.init_repo("canonical-promotion-stale-event-base")
        workflow = (
            "name: Deploy\non: workflow_dispatch\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - run: ssh deployer@production.example.invalid ./deploy-production.sh\n"
            "      - run: rsync -av build/ prod:/var/www\n"
            "      - run: sudo terraform apply -auto-approve\n"
        )

        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / ".github" / "workflows" / "deploy.yml", workflow)
        self.commit(repo, "ci: add reviewed deployment workflow")
        current_main_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "update-ref", "refs/remotes/origin/main", current_main_sha)

        self.git(repo, "checkout", "-q", "-B", "staging", base)
        self.write(repo / ".github" / "workflows" / "deploy.yml", workflow)
        self.write(repo / ".env.example", "APP_ENV=production\nRAZORPAY_MODE=prod\n")
        self.commit(repo, "chore: prepare staging promotion")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["baseline_alignment"]["destination_sha"], current_main_sha)
        self.assertNotIn(".github/workflows/deploy.yml: +", report)
        self.assertTrue(
            any(
                result["gate"] == "Deployment Risk"
                and result["status"] == "WARNING"
                and result["message"] == "Deployment-sensitive changes detected. Risk: LOW."
                for result in report_json["results"]
            ),
            report,
        )

    def test_canonical_staging_to_main_deployment_risk_blocks_real_final_tree_change(self) -> None:
        repo, base = self.init_repo("canonical-promotion-real-deploy-change")
        main_workflow = "name: Deploy\non: workflow_dispatch\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo reviewed deployment\n"
        staging_workflow = (
            "name: Deploy\non: workflow_dispatch\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - run: ssh deployer@production.example.invalid ./deploy-production.sh\n"
            "      - run: rsync -av build/ prod:/var/www\n"
            "      - run: sudo kubectl apply -f k8s/production.yml\n"
            "      - run: terraform apply -auto-approve\n"
        )

        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / ".github" / "workflows" / "deploy.yml", main_workflow)
        self.commit(repo, "ci: add reviewed deployment workflow")
        main_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        self.git(repo, "checkout", "-q", "-B", "staging", base)
        self.write(repo / ".github" / "workflows" / "deploy.yml", staging_workflow)
        self.commit(repo, "ci: add production deploy command")
        staging_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            main_sha,
            static_only=True,
            base_ref="main",
            head_ref="staging",
            head_sha=staging_sha,
        )

        self.assertNotEqual(code, 0, report)
        self.assertTrue(
            any(
                result["gate"] == "Deployment Risk"
                and result["status"] == "FAIL"
                and "structurally unsafe" in result["message"]
                for result in report_json["results"]
            ),
            report,
        )

    def test_workflow_has_no_framework_override_or_checkout_credentials(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pr-qa.yml").read_text(encoding="utf-8")
        self_workflow = (ROOT / ".github" / "workflows" / "pr-qa-self.yml").read_text(encoding="utf-8")
        caller = (ROOT / "examples" / "caller-workflow.yml").read_text(encoding="utf-8")
        self.assertNotIn("framework-ref", workflow + caller)
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("Fetch current pull request base branch", workflow)
        self.assertIn("refs/remotes/origin/${BASE_REF}", workflow)
        from release_pin import validate_workflow

        manifest = json.loads((ROOT / "policy/framework-releases.json").read_text())
        validate_workflow(workflow, manifest)
        self.assertIn("issues: write", workflow)
        self.assertIn("issues: write", self_workflow)
        self.assertIn("issues: write", caller)
        self.assertEqual(workflow.count("GH_TOKEN: ${{ github.token }}"), 8)
        # The starter onboarding caller consumes the centrally maintained workflow
        # and initially covers all PR boundaries.
        self.assertIn("@main", caller)
        self.assertNotIn("branches-ignore:", caller)
        self.assertIn("resolve_node_version.py", workflow)
        self.assertIn("resolve_php_version.py", workflow)
        self.assertIn("postgres:16", workflow)
        self.assertIn("POSTGRES_DB: telepathy_test", workflow)
        self.assertIn("CREATE ROLE runner LOGIN", workflow)
        self.assertIn("opentofu/setup-opentofu@v1", workflow)
        self.assertIn("tfsec_${TFSEC_VERSION}_linux_amd64.tar.gz", workflow)
        self.assertIn("name: pr-qa", self_workflow)

    def test_workflow_cli_contract_uses_approved_consumer_framework_release(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pr-qa.yml").read_text(encoding="utf-8")
        self.assertNotRegex(workflow, r'PR_QA_FRAMEWORK_RELEASE:\s*"pr-qa-v1-rc\d+"')
        self.assertIn("python3 .pr-qa-release-resolver/pr-qa/release_pin.py --resolve-for-consumer", workflow)
        self.assertIn("ref: ${{ steps.active-framework.outputs.release }}", workflow)
        self.assertIn("ref: ${{ needs.detect.outputs.framework_release }}", workflow)

        workflow_options = self.pr_qa_workflow_options(workflow)
        parser_source = (ROOT / "pr-qa" / "pr_qa.py").read_text(encoding="utf-8")
        parser_options = set(
            re.findall(r"add_argument\(\s*['\"](--[A-Za-z0-9][A-Za-z0-9_-]*)['\"]", parser_source)
        )
        parser_options.add("--help")  # Provided by argparse's default help action.
        missing = sorted(workflow_options - parser_options)
        self.assertEqual(missing, [])

        required_reuse_options = {
            "--technical-baseline-key-out",
            "--technical-baseline-in",
            "--technical-baseline-out",
            "--qa-packet-out",
            "--publish-pr-status-comment",
            "--status-json-in",
        }
        self.assertTrue(required_reuse_options <= workflow_options)
        self.assertTrue(required_reuse_options <= parser_options)
        self.assertEqual(sorted((workflow_options | {"--future-unsupported-option"}) - parser_options), ["--future-unsupported-option"])

    def test_release_drift_passes_when_release_sensitive_content_matches(self) -> None:
        engine = load_engine_module()
        repo = self.framework_release_repo("release-drift-match")

        state = engine.framework_release_state(repo)

        self.assertEqual(state["active_pr_qa_release"], "pr-qa-v1-test")
        self.assertEqual(state["framework_main_matches_active_release"], "PASS")
        self.assertEqual(state["release_required"], "NO")

    def test_audited_migration_policy_and_schema_changes_require_release(self) -> None:
        engine = load_engine_module()
        paths = (
            "policy/audited-migration-authorizations.json",
            "schemas/audited-migration-authorizations.schema.json",
        )
        for index, path in enumerate(paths):
            with self.subTest(path=path):
                repo = self.framework_release_repo(f"release-drift-audited-migration-change-{index}")
                self.write(repo / path, '{"changed": true}\n')

                state = engine.framework_release_state(repo)

                self.assertEqual(state["framework_main_matches_active_release"], "FAIL")
                self.assertEqual(state["release_required"], "YES")
                self.assertIn(path, state["release_sensitive_files"])
                self.assertIn(path, "\n".join(state["details"]))

    def test_missing_audited_migration_policy_and_schema_require_release(self) -> None:
        engine = load_engine_module()
        paths = (
            "policy/audited-migration-authorizations.json",
            "schemas/audited-migration-authorizations.schema.json",
        )
        for index, path in enumerate(paths):
            with self.subTest(path=path):
                repo = self.framework_release_repo(f"release-drift-audited-migration-missing-{index}")
                (repo / path).unlink()

                state = engine.framework_release_state(repo)

                self.assertEqual(state["framework_main_matches_active_release"], "FAIL")
                self.assertEqual(state["release_required"], "YES")
                self.assertIn(path, state["release_sensitive_files"])
                self.assertIn(path, "\n".join(state["details"]))

    def test_host_profile_changes_require_a_new_immutable_release(self) -> None:
        engine = load_engine_module()
        repo = self.framework_release_repo("release-drift-host-profile")
        profile = "actions/runtime-certifier/host-profiles/example.json"
        self.write(repo / profile, '{"schema_version": 1}\n')
        state = engine.framework_release_state(repo)
        self.assertEqual(state["framework_main_matches_active_release"], "FAIL")
        self.assertEqual(state["release_required"], "YES")
        self.assertIn(profile, state["release_sensitive_files"])

    def test_release_drift_fails_when_pr_qa_engine_changes(self) -> None:
        engine = load_engine_module()
        repo = self.framework_release_repo("release-drift-engine")
        self.write(repo / "pr-qa" / "pr_qa.py", "print('changed')\n")

        state = engine.framework_release_state(repo)

        self.assertEqual(state["framework_main_matches_active_release"], "FAIL")
        self.assertEqual(state["release_required"], "YES")
        self.assertIn("pr-qa/pr_qa.py", "\n".join(state["details"]))

    def test_release_drift_fails_when_policy_or_runtime_dependency_changes(self) -> None:
        engine = load_engine_module()
        repo = self.framework_release_repo("release-drift-policy")
        self.write(repo / "policy" / "pr-qa-policy.json", "{\"version\": 2}\n")
        self.write(repo / "pr-qa" / "adapters" / "php.py", "PHP = 'changed'\n")

        state = engine.framework_release_state(repo)

        self.assertEqual(state["framework_main_matches_active_release"], "FAIL")
        self.assertEqual(state["release_required"], "YES")
        details = "\n".join(state["details"])
        self.assertIn("policy/pr-qa-policy.json", details)
        self.assertIn("pr-qa/adapters/php.py", details)

    def test_release_drift_fails_when_runtime_certifier_changes_after_active_release(self) -> None:
        engine = load_engine_module()
        repo = self.framework_release_repo("release-drift-commit")
        self.write(repo / "tools" / "runtime_certifier.py", "print('runtime certifier changed')\n")
        self.commit(repo, "feat: update runtime certifier")

        state = engine.framework_release_state(repo)

        self.assertEqual(state["framework_main_matches_active_release"], "FAIL")
        self.assertEqual(state["release_required"], "YES")
        self.assertIn("tools/runtime_certifier.py", "\n".join(state["details"]))

    def test_release_drift_ignores_activation_only_pin_change(self) -> None:
        engine = load_engine_module()
        repo = self.framework_release_repo("release-drift-activation")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", 'env:\n  PR_QA_FRAMEWORK_RELEASE: "pr-qa-v1-test"\n')
        self.commit(repo, "chore: activate release")

        state = engine.framework_release_state(repo)

        self.assertEqual(state["framework_main_matches_active_release"], "PASS")
        self.assertEqual(state["release_required"], "NO")

    def test_release_drift_fails_closed_when_active_release_cannot_be_resolved(self) -> None:
        engine = load_engine_module()
        repo = self.framework_release_repo("release-drift-missing-tag")
        self.write(
            repo / ".github" / "workflows" / "pr-qa.yml",
            'env:\n  PR_QA_FRAMEWORK_RELEASE: "pr-qa-v1-missing"\n',
        )

        state = engine.framework_release_state(repo)

        self.assertEqual(state["active_pr_qa_release"], "pr-qa-v1-missing")
        self.assertEqual(state["framework_main_matches_active_release"], "FAIL")
        self.assertEqual(state["release_required"], "YES")

    def test_release_drift_report_exposes_requested_fields_without_blocking_merge(self) -> None:
        repo = self.framework_release_repo("release-drift-report")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.git(repo, "checkout", "-q", "-b", "feature/release-drift")
        self.write(repo / "pr-qa" / "pr_qa.py", "print('changed')\n")
        self.commit(repo, "fix: change framework")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=False,
            repository="Synergie-ITCI/.github",
            extra_args=["--repository-profile", "framework", "--no-command-runs"],
        )

        self.assertEqual(code, 0, report)
        self.assertIn("ACTIVE_PR_QA_RELEASE: pr-qa-v1-test", report)
        self.assertIn("FRAMEWORK_MAIN_MATCHES_ACTIVE_RELEASE: FAIL", report)
        self.assertIn("RELEASE_REQUIRED: YES", report)
        self.assertEqual(report_json["summary"]["active_pr_qa_release"], "pr-qa-v1-test")
        self.assertEqual(report_json["summary"]["framework_main_matches_active_release"], "FAIL")
        self.assertEqual(report_json["summary"]["release_required"], "YES")
        release_result = next(result for result in report_json["results"] if result["gate"] == "Release Drift")
        self.assertFalse(release_result["blocking"])

    def pr_qa_workflow_options(self, workflow: str) -> set[str]:
        lines = workflow.splitlines()
        options: set[str] = set()
        index = 0
        while index < len(lines):
            line = lines[index]
            if "python3 .pr-qa-framework/pr-qa/pr_qa.py" not in line:
                index += 1
                continue
            command = [line]
            index += 1
            while index < len(lines):
                command.append(lines[index])
                if not lines[index].rstrip().endswith("\\"):
                    break
                index += 1
            command_text = "\n".join(command)
            options.update(re.findall(r"(?<![\w-])(--[A-Za-z0-9][A-Za-z0-9_-]*)", command_text))
            if '"${profile_args[@]}"' in command_text:
                options.add("--repository-profile")
            index += 1
        return options

    def framework_release_repo(self, name: str) -> Path:
        repo = self.tmp / name
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "qa@example.invalid")
        self.git(repo, "config", "user.name", "QA Regression")
        self.write(repo / ".github" / "workflows" / "pr-qa.yml", 'env:\n  PR_QA_FRAMEWORK_RELEASE: "pr-qa-v1-test"\n')
        self.write(repo / ".github" / "pr-qa.yml", self.base_config(profile="framework"))
        self.write(repo / ".github" / "CODEOWNERS", "* @synergie/security\n")
        self.write(repo / "policy" / "audited-migration-authorizations.json", "[]\n")
        self.write(repo / "policy" / "pr-qa-policy.json", "{\"version\": 1}\n")
        self.write(
            repo / "schemas" / "audited-migration-authorizations.schema.json",
            "{\"type\": \"array\"}\n",
        )
        self.write(repo / "pr-qa" / "pr_qa.py", "print('engine')\n")
        self.write(repo / "pr-qa" / "resolve_node_version.py", "print('node')\n")
        self.write(repo / "pr-qa" / "resolve_php_version.py", "print('php')\n")
        self.write(repo / "pr-qa" / "adapters" / "__init__.py", "")
        self.write(repo / "pr-qa" / "adapters" / "php.py", "PHP = 'runtime'\n")
        self.write(repo / "docs" / "guide.md", "# docs\n")
        self.commit(repo, "chore: baseline")
        self.git(repo, "tag", "pr-qa-v1-test")
        return repo

    def test_node_version_resolver_honors_supported_engine_major(self) -> None:
        repo = self.tmp / "node-version-24"
        repo.mkdir()
        self.write(
            repo / "package.json",
            json.dumps({"engines": {"node": "^24.3.0 || >=26.0.0"}}),
        )

        completed = subprocess.run(["python3", str(NODE_RESOLVER), str(repo)], text=True, capture_output=True, check=False)

        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.strip(), "node-version=24")

    def test_node_version_resolver_preserves_default_without_engine(self) -> None:
        repo = self.tmp / "node-version-default"
        repo.mkdir()
        self.write(repo / "package.json", json.dumps({"dependencies": {}}))

        completed = subprocess.run(["python3", str(NODE_RESOLVER), str(repo)], text=True, capture_output=True, check=False)

        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.strip(), "node-version=20")

    def test_php_version_resolver_honors_locked_package_runtime_floor(self) -> None:
        repo = self.tmp / "php-version-84"
        repo.mkdir()
        self.write(
            repo / "composer.lock",
            json.dumps(
                {
                    "packages": [
                        {
                            "name": "symfony/yaml",
                            "require": {"php": ">=8.4.1"},
                        }
                    ],
                    "packages-dev": [],
                    "platform": {"php": "^8.2"},
                }
            ),
        )

        completed = subprocess.run(["python3", str(PHP_RESOLVER), str(repo)], text=True, capture_output=True, check=False)

        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.strip(), "php-version=8.4")

    def test_php_version_resolver_preserves_default_without_higher_floor(self) -> None:
        repo = self.tmp / "php-version-default"
        repo.mkdir()
        self.write(repo / "composer.json", json.dumps({"require": {"php": "^8.2"}}))

        completed = subprocess.run(["python3", str(PHP_RESOLVER), str(repo)], text=True, capture_output=True, check=False)

        self.assertEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout.strip(), "php-version=8.2")

    def test_php_pint_failure_path_parser_extracts_only_reported_php_files(self) -> None:
        sys.path.insert(0, str(ROOT / "pr-qa"))
        try:
            from adapters.php import pint_failure_paths
        finally:
            sys.path.pop(0)

        output = """
  ──────────────────────────────────────────────────────────────────── Laravel
    FAIL   ......................................... 863 files, 8 style issues
  ⨯ app/Http/Controllers/API/ToBeDeleted/AgoraController.php     phpdoc_indent
  ⨯ app/Http/Controllers/AppointmentController.php phpdoc_indent, fully_quali…
  plain diagnostic line
"""

        self.assertEqual(
            pint_failure_paths(output),
            [
                "app/Http/Controllers/API/ToBeDeleted/AgoraController.php",
                "app/Http/Controllers/AppointmentController.php",
            ],
        )

    def test_php_pint_formats_only_changed_php_files_not_legacy_debt(self) -> None:
        sys.path.insert(0, str(ROOT / "pr-qa"))
        try:
            from adapters.php import PhpAdapter
            from adapters.base import PASS, PRContext
        finally:
            sys.path.pop(0)

        repo = self.tmp / "php-pint-changed-only"
        self.write(repo / "vendor" / "bin" / "pint", "")
        self.write(repo / "app" / "LegacyBad.php", "<?php echo 'legacy';\n")
        self.write(repo / "app" / "ChangedClean.php", "<?php echo 'changed';\n")
        args_file = self.tmp / "pint-args.txt"
        fake_php = self.bin / "php"
        fake_php.write_text(
            "#!/usr/bin/env python3\n"
            "import os, pathlib, sys\n"
            "pathlib.Path(os.environ['PINT_ARGS_FILE']).write_text(' '.join(sys.argv[1:]), encoding='utf-8')\n"
            "sys.exit(1 if any('LegacyBad.php' in arg for arg in sys.argv[1:]) else 0)\n",
            encoding="utf-8",
        )
        fake_php.chmod(0o755)
        ctx = PRContext(
            repo=repo,
            config={"runtime": {"install_dependencies": False}},
            policy={},
            changed_files=["app/ChangedClean.php"],
        )

        with mock.patch.dict(os.environ, {"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""), "PINT_ARGS_FILE": str(args_file)}):
            results = PhpAdapter().format(ctx, [repo])

        self.assertEqual(results[0].status, PASS)
        self.assertIn("app/ChangedClean.php", args_file.read_text(encoding="utf-8"))
        self.assertNotIn("app/LegacyBad.php", args_file.read_text(encoding="utf-8"))

    def test_php_pint_changed_file_formatting_failure_still_blocks(self) -> None:
        sys.path.insert(0, str(ROOT / "pr-qa"))
        try:
            from adapters.php import PhpAdapter
            from adapters.base import FAIL, PRContext
        finally:
            sys.path.pop(0)

        repo = self.tmp / "php-pint-changed-fails"
        self.write(repo / "vendor" / "bin" / "pint", "")
        self.write(repo / "app" / "ChangedBad.php", "<?php echo 'bad';\n")
        fake_php = self.bin / "php"
        fake_php.write_text("#!/usr/bin/env bash\necho 'changed file needs formatting'\nexit 1\n", encoding="utf-8")
        fake_php.chmod(0o755)
        ctx = PRContext(
            repo=repo,
            config={"runtime": {"install_dependencies": False}},
            policy={},
            changed_files=["app/ChangedBad.php"],
        )

        sys.path.insert(0, str(ROOT / "pr-qa"))
        try:
            with mock.patch.dict(os.environ, {"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "")}):
                results = PhpAdapter().format(ctx, [repo])
        finally:
            sys.path.pop(0)

        self.assertEqual(results[0].status, FAIL)
        self.assertIn("Laravel Pint failed", results[0].message)

    def test_php_pint_no_changed_php_files_does_not_scan_tree(self) -> None:
        sys.path.insert(0, str(ROOT / "pr-qa"))
        try:
            from adapters.php import PhpAdapter
            from adapters.base import PASS, PRContext
        finally:
            sys.path.pop(0)

        repo = self.tmp / "php-pint-no-php-changes"
        self.write(repo / "vendor" / "bin" / "pint", "")
        self.write(repo / "app" / "LegacyBad.php", "<?php echo 'legacy';\n")
        fake_php = self.bin / "php"
        fake_php.write_text("#!/usr/bin/env bash\nexit 99\n", encoding="utf-8")
        fake_php.chmod(0o755)
        ctx = PRContext(
            repo=repo,
            config={"runtime": {"install_dependencies": False}},
            policy={},
            changed_files=["README.md"],
        )

        with mock.patch.dict(os.environ, {"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "")}):
            results = PhpAdapter().format(ctx, [repo])

        self.assertEqual(results[0].status, PASS)
        self.assertEqual(ctx.command_log, [])
        self.assertIn("No changed PHP files", results[0].message)

    def test_timeout_bytes_are_normalized_before_command_logging(self) -> None:
        sys.path.insert(0, str(ROOT / "pr-qa"))
        try:
            from adapters.base import PRContext
        finally:
            sys.path.pop(0)

        repo = self.tmp / "timeout-bytes"
        repo.mkdir()
        ctx = PRContext(repo=repo, config={}, policy={}, changed_files=[])

        with mock.patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(["fake"], timeout=1, output=b"stdout bytes", stderr=b"stderr bytes"),
        ):
            outcome = ctx.run(["fake"], cwd=repo, timeout=1)

        self.assertTrue(outcome.timed_out)
        self.assertIsInstance(outcome.stdout, str)
        self.assertIsInstance(outcome.stderr, str)
        self.assertIn("stdout bytes", outcome.concise_output())
        self.assertIn("stderr bytes", outcome.concise_output())
        self.assertTrue(ctx.command_log)

    def test_python_adapter_uses_current_interpreter_without_python_shim(self) -> None:
        fake_bin = self.tmp / "python-path-without-python"
        fake_bin.mkdir()
        fake_gitleaks = fake_bin / "gitleaks"
        fake_gitleaks.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        fake_gitleaks.chmod(0o755)
        fake_python = fake_bin / "python"
        fake_python.write_text("#!/usr/bin/env bash\nexit 127\n", encoding="utf-8")
        fake_python.chmod(0o755)
        fake_pip_audit = fake_bin / "pip-audit"
        fake_pip_audit.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        fake_pip_audit.chmod(0o755)
        repo, base = self.init_repo("python-no-python-shim")
        self.write(repo / ".github" / "pr-qa.yml", self.base_config() + "runtime:\n  install_dependencies: false\n  allow_network_installs: false\n")
        self.git(repo, "add", ".github/pr-qa.yml")
        self.git(repo, "commit", "-q", "-m", "chore: configure python fixture qa")
        base = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        self.write(repo / "app.py", "print('ok')\n")
        self.commit(repo, "feat: add python fixture")
        env = dict(self.env)
        env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
        event = repo / "event.json"
        event.write_text(
            json.dumps(
                {
                    "pull_request": {
                        "number": 123,
                        "user": {"login": "SaurabhVermaIN"},
                        "base": {"sha": base, "ref": "main"},
                        "head": {"sha": "HEAD", "ref": "feature/regression"},
                        "body": "## Business Purpose\nRegression.\n## Testing Performed\nUnit.\n## Rollback Strategy\nRevert.\n## Linked Issue\nhttps://github.com/Synergie-ITCI/.github/issues/123\n## PR Consolidation\nADDITIONAL_PR_REQUIRED: NO\n\nREMAINING_PR_COUNT: 0\n",
                    }
                }
            ),
            encoding="utf-8",
        )

        completed = subprocess.run(
            [
                sys.executable,
                str(ENGINE),
                "--repo",
                str(repo),
                "--event-path",
                str(event),
                "--out",
                str(repo / "report.md"),
                "--json-out",
                str(repo / "report.json"),
            ],
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

        report = (repo / "report.md").read_text(encoding="utf-8")
        report_json = json.loads((repo / "report.json").read_text(encoding="utf-8"))
        commands = json.loads((repo / "report.json").read_text(encoding="utf-8"))["commands"]
        self.assertNotIn("No such file or directory: 'python'", completed.stderr + report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Build"], "PASS")
        self.assertTrue(any(sys.executable in command["command"] and "compileall" in command["command"] for command in commands))
        self.assertFalse(any(command["command"].startswith("python -m compileall") for command in commands))

    def test_terraform_adapter_uses_opentofu_without_apply(self) -> None:
        tofu_log = self.tmp / "tofu.log"
        fake_tofu = self.bin / "tofu"
        fake_tofu.write_text(
            f"""#!/usr/bin/env bash
printf '%s\\n' "$*" >> {tofu_log}
if printf '%s\\n' "$*" | grep -q 'apply'; then
  exit 99
fi
exit 0
""",
            encoding="utf-8",
        )
        fake_tofu.chmod(0o755)
        fake_tfsec = self.bin / "tfsec"
        fake_tfsec.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        fake_tfsec.chmod(0o755)

        repo, base = self.init_repo("opentofu-validation")
        self.write(repo / "aws" / "main.tf", 'terraform {\n  required_version = ">= 1.6.0"\n}\n')
        self.commit(repo, "feat: add infrastructure skeleton")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base)
        commands = tofu_log.read_text(encoding="utf-8")

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Build"], "PASS")
        self.assertIn("fmt -check -recursive", commands)
        self.assertIn("init -input=false -no-color -backend=false", commands)
        self.assertIn("validate -no-color", commands)
        self.assertNotIn("apply", commands)

    def test_output_redaction_removes_fake_tokens(self) -> None:
        code = "from adapters.base import redact; print(redact('token=\"ghp_abcdefghijklmnopqrstuvwxyz123456\"'))"
        completed = subprocess.run(["python3", "-c", code], cwd=ROOT / "pr-qa", text=True, capture_output=True, check=False)
        self.assertEqual(completed.returncode, 0)
        self.assertIn("[REDACTED]", completed.stdout)
        self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz123456", completed.stdout)

    def test_emergency_override_rejects_normal_user_without_changing_findings(self) -> None:
        repo, base = self.init_repo("override-normal-user")
        self.write(repo / ".env", "PASSWORD=\"super-secret-value\"\n")
        self.commit(repo, "feat: add env")
        baseline_code, _, baseline_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)
        override_code, _, override_json, audit_path = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            actor="ordinary-user",
            pr_author="ordinary-user",
            override_reason="Emergency production continuity request.",
        )

        self.assertNotEqual(baseline_code, 0)
        self.assertEqual(override_code, baseline_code)
        self.assertEqual(override_json["summary"], baseline_json["summary"])
        self.assertEqual(override_json["results"], baseline_json["results"])
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        self.assertFalse(audit["authorized"])
        self.assertEqual(audit["decision"], "REJECTED_UNAUTHORIZED_ACTOR")
        self.assertEqual(audit["actor"], "ordinary-user")
        self.assertEqual(audit["pr_author"], "ordinary-user")

    def test_emergency_override_records_saurabh_author_exception(self) -> None:
        repo, base = self.init_repo("override-authorised-user")
        self.write(repo / ".env", "PASSWORD=\"super-secret-value\"\n")
        self.commit(repo, "feat: add env")
        baseline_code, _, baseline_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)
        code, _, report_json, audit_path = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            actor="SaurabhVermaIN",
            pr_author="SaurabhVermaIN",
            override_reason="Emergency production continuity request.",
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(code, baseline_code)
        self.assertEqual(report_json["summary"], baseline_json["summary"])
        self.assertEqual(report_json["results"], baseline_json["results"])
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        self.assertTrue(audit["authorized"])
        self.assertTrue(audit["actor_authorized"])
        self.assertFalse(audit["administrator_bypass_required"])
        self.assertTrue(audit["saurabh_author_exception"])
        self.assertFalse(audit["self_approval_allowed"])
        self.assertTrue(audit["self_merge_authorized"])
        self.assertEqual(audit["decision"], "SAURABH_AUTHOR_EXCEPTION_RECORDED")
        self.assertEqual(audit["actor"], "SaurabhVermaIN")
        self.assertEqual(audit["pr_author"], "SaurabhVermaIN")
        self.assertEqual(audit["repository"], repo.name)
        self.assertEqual(audit["branch"], "feature/regression")
        self.assertEqual(audit["pr_number"], 123)
        self.assertRegex(audit["commit_sha"], r"^[0-9a-f]{40}$")
        self.assertEqual(audit["qa_summary"]["overall_result"], report_json["summary"]["overall_result"])
        self.assertEqual(audit["qa_summary"]["gate_statuses"], report_json["summary"]["gate_statuses"])
        self.assertTrue(any(finding["gate"] == "Repository Integrity" for finding in audit["qa_summary"]["failed_findings"]))
        self.assertEqual(audit["record_sha256"], self.override_digest(audit))

    def test_emergency_override_records_executive_review_for_developer_pr(self) -> None:
        repo, base = self.init_repo("override-other-author")
        self.write(repo / ".env", "PASSWORD=\"super-secret-value\"\n")
        self.commit(repo, "feat: add env")
        code, _, report_json, audit_path = self.run_engine_with_artifacts(
            repo,
            base,
            static_only=True,
            actor="SaurabhVermaIN",
            pr_author="another-author",
            override_reason="Emergency production continuity request.",
        )

        self.assertNotEqual(code, 0)
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        self.assertTrue(audit["authorized"])
        self.assertTrue(audit["actor_authorized"])
        self.assertFalse(audit["administrator_bypass_required"])
        self.assertFalse(audit["self_approval_allowed"])
        self.assertFalse(audit["self_merge_authorized"])
        self.assertEqual(audit["decision"], "EXECUTIVE_RELEASE_AUTHORITY_REVIEW_RECORDED")
        self.assertEqual(audit["actor"], "SaurabhVermaIN")
        self.assertEqual(audit["pr_author"], "another-author")
        self.assertEqual(audit["qa_summary"]["gate_statuses"], report_json["summary"]["gate_statuses"])

    def test_pr_status_comment_multiple_blockers_are_compact_and_non_duplicative(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "staging",
                "feature/work",
                [
                    {"gate": "Tests", "status": "FAIL", "blocking": True, "message": "Tests failed."},
                    {"gate": "Tests", "status": "FAIL", "blocking": True, "message": "Tests failed.", "details": ["tests/AuthTest.php:12"]},
                    {"gate": "Repository Hygiene", "status": "FAIL", "blocking": True, "message": "Branch is behind."},
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "behind"}, "reviews": []},
        )

        self.assertIn("STATUS: BLOCKED", body)
        self.assertIn("PR QA BLOCKED", body)
        self.assertIn("- Automated tests failed", body)
        self.assertIn("- Your branch is behind staging", body)
        self.assertEqual(body.count("What failed:\nTests"), 1)
        self.assertIn("Technical details:\n- tests/AuthTest.php:12", body)
        self.assertIn("SAURABH APPROVAL REQUIRED: NO", body)
        self.assertIn("Retarget this same PR to `development`", body)
        self.assertIn("does not promote a feature branch directly to `staging`", body)
        self.assertIn("do not create a replacement PR", body)
        self.assertNotIn("Update branch", body)

    def test_actions_failure_summary_renders_phase_1_blocker_before_enforcement(self) -> None:
        engine = load_engine_module()
        summary = engine.render_pr_failure_summary(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [
                    {
                        "gate": "Repository Hygiene",
                        "status": "FAIL",
                        "blocking": True,
                        "message": "Accidental merge commits detected.",
                        "details": ["abc123", "def456"],
                    }
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
        )

        self.assertIn("PR QA BLOCKED", summary)
        self.assertIn("What failed:\nRepository Hygiene", summary)
        self.assertIn("Why:\nYour feature branch contains merge commits.", summary)
        self.assertIn("feature branches to stay linear", summary)
        self.assertIn("review, audit, and promote safely", summary)
        self.assertIn(
            "What to do:\nRepair the same feature branch if it is safe to do so: rebase it onto the latest `development` branch, resolve conflicts, and push that branch to update this PR. Use a replacement branch/PR only when same-branch history repair is unsafe or impossible.",
            summary,
        )
        self.assertIn("Technical details:\n- Unexpected merge commits detected: 2.", summary)

    def test_actions_failure_summary_annotation_contains_safe_reason(self) -> None:
        engine = load_engine_module()
        summary = engine.render_pr_failure_summary(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [{"gate": "Tests", "status": "FAIL", "blocking": True, "message": "php artisan test failed."}],
            ),
            self.status_event("developer"),
            self.status_policy(),
        )

        annotation = engine.actions_error_annotation(summary)

        self.assertEqual(annotation, "::error title=PR QA BLOCKED::php artisan test failed.")

    def test_failure_summary_uses_reported_test_location_and_command(self) -> None:
        engine = load_engine_module()
        report = self.status_report(
            "FAIL", "staging", "feature/work",
            [{"gate": "Tests", "status": "FAIL", "blocking": True,
              "message": "apps/api: Pytest failed.",
              "details": ["FAILED tests/unit/test_roles.py::test_scope - AssertionError"]}],
        )
        report["summary"]["repository"] = "Synergie-ITCI/programme-management-platform"
        report["commands"] = [{"command": "pytest", "cwd": "/home/runner/work/programme-management-platform/programme-management-platform/apps/api", "exit_code": 1, "skipped": False}]

        summary = engine.render_pr_failure_summary(report, self.status_event("developer"), self.status_policy())

        self.assertIn("Quality-check result: FAIL", summary)
        self.assertIn("PR-QA merge readiness: BLOCKED", summary)
        self.assertIn("GitHub merge enforcement: UNKNOWN", summary)
        self.assertIn("Why it matters: PR-QA cannot report a ready result", summary)
        self.assertIn("Where:\ntests/unit/test_roles.py::test_scope", summary)
        self.assertIn("Reproduce:\ncd apps/api && pytest", summary)

        report["commands"][0]["command"] = "pytest; echo unsafe"
        self.assertNotIn("Reproduce:", engine.render_pr_failure_summary(report, self.status_event("developer"), self.status_policy()))
        report["summary"]["overall_result"] = "PASS"
        self.assertEqual(engine.render_pr_failure_summary(report, self.status_event("developer"), self.status_policy()), "")

    def test_actions_failure_summary_cli_writes_job_summary_and_redacts_secrets(self) -> None:
        engine = load_engine_module()
        fake_token = "ghp_FAKEtokenForRegressionOnly1234567890"
        report = self.tmp / "failure-report.json"
        event = self.tmp / "failure-event.json"
        step_summary = self.tmp / "step-summary.md"
        report.write_text(
            json.dumps(
                self.status_report(
                    "FAIL",
                    "development",
                    "feature/work",
                    [
                        {
                            "gate": "Secrets",
                            "status": "FAIL",
                            "blocking": True,
                            "message": f"Potential token detected: {fake_token}",
                            "details": [f"token = {fake_token}"],
                        }
                    ],
                )
            ),
            encoding="utf-8",
        )
        event.write_text(json.dumps(self.status_event("developer")), encoding="utf-8")
        stdout = StringIO()

        with mock.patch.dict(
            os.environ,
            {
                "GITHUB_STEP_SUMMARY": str(step_summary),
                "PR_QA_EMIT_FAILURE_SUMMARY": "true",
                "GH_TOKEN": "",
                "GITHUB_TOKEN": "",
            },
        ), redirect_stdout(stdout):
            code = engine.publish_pr_status_comment_cli(
                argparse.Namespace(event_path=str(event), status_json_in=str(report), json_out=""),
                self.status_policy(),
            )

        output = stdout.getvalue()
        summary_text = step_summary.read_text(encoding="utf-8")
        self.assertEqual(code, 0)
        self.assertIn("::error title=PR QA BLOCKED::PR-QA detected a possible committed secret.", output)
        self.assertIn("What failed:\nSecrets", summary_text)
        self.assertIn("Why:\nPR-QA detected a possible committed secret.", summary_text)
        self.assertIn("What to do:\nRemove the committed secret or unsafe secret-bearing file.", summary_text)
        self.assertNotIn(fake_token, output)
        self.assertNotIn(fake_token, summary_text)
        self.assertIn("[REDACTED]", output)

    def test_actions_failure_summary_success_emits_no_false_failure_annotation(self) -> None:
        engine = load_engine_module()
        report = self.tmp / "pass-report.json"
        event = self.tmp / "pass-event.json"
        step_summary = self.tmp / "pass-step-summary.md"
        report.write_text(json.dumps(self.status_report("PASS", "development", "feature/work", [])), encoding="utf-8")
        event.write_text(json.dumps(self.status_event("developer")), encoding="utf-8")
        stdout = StringIO()

        with mock.patch.dict(
            os.environ,
            {
                "GITHUB_STEP_SUMMARY": str(step_summary),
                "PR_QA_EMIT_FAILURE_SUMMARY": "true",
                "GH_TOKEN": "",
                "GITHUB_TOKEN": "",
            },
        ), redirect_stdout(stdout):
            code = engine.publish_pr_status_comment_cli(
                argparse.Namespace(event_path=str(event), status_json_in=str(report), json_out=""),
                self.status_policy(),
            )

        self.assertEqual(code, 0)
        self.assertNotIn("::error", stdout.getvalue())
        self.assertFalse(step_summary.exists())

    def test_enforcement_steps_emit_summary_before_preserving_nonzero_exit(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pr-qa.yml").read_text(encoding="utf-8")
        self.assertNotIn("run: exit 1", workflow)
        for step_name in ("Enforce Phase 1 static preflight", "Enforce final PR QA result"):
            start = workflow.index(f"- name: {step_name}")
            chunk = workflow[start : workflow.index("\n      - name:", start + 1) if "\n      - name:" in workflow[start + 1 :] else len(workflow)]
            self.assertIn('PR_QA_EMIT_FAILURE_SUMMARY: "true"', chunk)
            self.assertIn("--publish-pr-status-comment", chunk)
            self.assertIn("--status-json-in pr-qa-results/pr-quality-report.json", chunk)
            self.assertLess(chunk.index("--publish-pr-status-comment"), chunk.index("exit 1"))

    def test_pr_status_comment_explains_repository_hygiene_failure_with_next_action(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [
                    {
                        "gate": "Repository Hygiene",
                        "status": "FAIL",
                        "blocking": True,
                        "message": "Accidental merge commits detected.",
                        "details": [
                            "abc123 Merge branch 'development' into feature/work",
                            "def456 Merge branch 'main' into feature/work",
                            "fedcba Merge branch 'staging' into feature/work",
                        ],
                    }
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("What failed:\nRepository Hygiene", body)
        self.assertIn("Why:\nYour feature branch contains merge commits.", body)
        self.assertIn("feature branches to stay linear", body)
        self.assertIn("review, audit, and promote safely", body)
        self.assertIn(
            "What to do:\nRepair the same feature branch if it is safe to do so: rebase it onto the latest `development` branch, resolve conflicts, and push that branch to update this PR. Use a replacement branch/PR only when same-branch history repair is unsafe or impossible.",
            body,
        )
        self.assertIn("Technical details:\n- Unexpected merge commits detected: 3.", body)

    def test_repository_hygiene_non_merge_commit_guidance_is_unchanged(self) -> None:
        engine = load_engine_module()

        reason = engine.developer_failure_reason_for_gate("Repository Hygiene", "Merge conflict markers found in changed files.")
        action = engine.developer_next_action_for_gate("Repository Hygiene", "Merge conflict markers found in changed files.")
        details = engine.developer_technical_details_for_result(
            "Repository Hygiene",
            "Merge conflict markers found in changed files.",
            ["app/Service.php:12"],
        )

        self.assertEqual(reason, "Merge conflict markers found in changed files.")
        self.assertEqual(action, "Resolve the conflict markers in the changed files, then push again.")
        self.assertEqual(details, ["app/Service.php:12"])

    def test_pr_status_comment_explains_secret_failure_actionably(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [
                    {
                        "gate": "Secrets",
                        "status": "FAIL",
                        "blocking": True,
                        "message": "Potential generic-api-key found.",
                        "details": ["config/example.php:27"],
                    }
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("PR QA BLOCKED", body)
        self.assertIn("What failed:\nSecrets", body)
        self.assertIn("Why:\nPR-QA detected a possible committed secret.", body)
        self.assertIn("What to do:\nRemove the committed secret or unsafe secret-bearing file.", body)
        self.assertIn("Technical details:\n- config/example.php:27", body)
        self.assertIn("Use PR QA BLOCKED below", body)

    def test_pr_status_comment_explains_test_failure_with_next_action(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [
                    {
                        "gate": "Tests",
                        "status": "FAIL",
                        "blocking": True,
                        "message": "php artisan test failed.",
                        "details": ["tests/Feature/LoginTest.php:18"],
                    }
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("What failed:\nTests", body)
        self.assertIn("Why:\nphp artisan test failed.", body)
        self.assertIn("Technical details:\n- tests/Feature/LoginTest.php:18", body)
        self.assertIn("Fix the failing test or build command shown in the technical details", body)
        self.assertIn("push the same branch to update this PR", body)
        self.assertNotIn("replacement branch", body.lower())
        self.assertNotIn("new pull request", body.lower())

    def test_pr_status_comment_explains_deployment_failure_actionably(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [
                    {
                        "gate": "Deployment Risk",
                        "status": "FAIL",
                        "blocking": True,
                        "message": "Production workflow allows push deployment.",
                        "details": [".github/workflows/production-deploy.yml"],
                    }
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("What failed:\nDeployment Risk", body)
        self.assertIn("Why:\nProduction workflow allows push deployment.", body)
        self.assertIn("Technical details:\n- .github/workflows/production-deploy.yml", body)
        self.assertIn("Update the affected workflow or deployment change", body)

    def test_pr_status_comment_explains_migration_failure_actionably(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "staging",
                "development",
                [
                    {
                        "gate": "Migration Risk",
                        "status": "FAIL",
                        "blocking": True,
                        "message": "DROP COLUMN detected in migration up().",
                        "details": ["database/migrations/2026_01_01_000000_update_users.php"],
                    }
                ],
            ),
            self.status_event("developer", base_ref="staging", head_ref="development"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("DEVELOPER_HANDOFF_READY: NO", body)
        self.assertIn("What failed:\nMigration Risk", body)
        self.assertIn("Why:\nDROP COLUMN detected in migration up().", body)
        self.assertIn("Technical details:\n- database/migrations/2026_01_01_000000_update_users.php", body)
        self.assertIn("Make the migration forward-safe", body)

    def test_pr_status_comment_explains_protected_resource_failure_actionably(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [
                    {
                        "gate": "Protected Resources",
                        "status": "FAIL",
                        "blocking": True,
                        "message": "CODEOWNERS evidence missing.",
                        "details": [".github/workflows/pr-qa.yml"],
                    }
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("What failed:\nProtected Resources", body)
        self.assertIn("Why:\nCODEOWNERS evidence missing.", body)
        self.assertIn("Technical details:\n- .github/workflows/pr-qa.yml", body)
        self.assertIn("Add the required ownership/review evidence", body)

    def test_pr_status_comment_explains_generic_failure_actionably(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [
                    {
                        "gate": "Custom Gate",
                        "status": "FAIL",
                        "blocking": True,
                        "message": "Custom validation failed.",
                        "details": ["docs/release.md"],
                    }
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("What failed:\nCustom Gate", body)
        self.assertIn("Why:\nCustom validation failed.", body)
        self.assertIn("Technical details:\n- docs/release.md", body)
        self.assertIn("Next action: review the technical details or contact the repository maintainer.", body)

    def test_pr_status_comment_ready_without_review_for_non_gate_c_transitions(self) -> None:
        engine = load_engine_module()
        feature_body = engine.render_pr_status_comment(
            self.status_report("PASS", "development", "feature/work", []),
            self.status_event("developer", base_ref="development", head_ref="feature/work"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )
        staging_body = engine.render_pr_status_comment(
            self.status_report("PASS", "staging", "development", []),
            self.status_event("developer", base_ref="staging", head_ref="development"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("STATUS: READY TO MERGE", feature_body)
        self.assertIn("SAURABH APPROVAL REQUIRED: NO", feature_body)
        self.assertIn("STATUS: READY TO MERGE", staging_body)
        self.assertIn("DEVELOPER_HANDOFF_READY: YES", staging_body)
        self.assertIn("SAURABH APPROVAL REQUIRED: NO", staging_body)

    def test_pr_status_comment_marks_staging_handoff_not_ready_when_branch_is_behind(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report("PASS", "staging", "development", []),
            self.status_event("developer", base_ref="staging", head_ref="development"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "behind"}, "reviews": []},
        )

        self.assertIn("STATUS: BLOCKED", body)
        self.assertIn("DEVELOPER_HANDOFF_READY: NO", body)
        self.assertIn("What failed:\nBranch history", body)
        self.assertIn("Why:\nYour development branch is behind staging.", body)
        self.assertIn("What to do:\nUse the repository's governed lineage proof or approved tree-neutral alignment procedure, then update this same promotion PR.", body)
        self.assertIn("Do not merge the destination branch backward into the source", body)
        self.assertNotIn("policy failure", body.lower())

    def test_pr_status_comment_marks_staging_handoff_not_ready_when_required_context_missing(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report("PASS", "staging", "development", []),
            self.status_event("developer", base_ref="staging", head_ref="development"),
            self.status_policy(),
            {
                "pull_request": {"mergeable_state": "clean"},
                "required_contexts": ["pr-qa / Pull Request Quality Assurance"],
                "live_contexts": [],
                "reviews": [],
            },
        )

        self.assertIn("STATUS: BLOCKED", body)
        self.assertIn("DEVELOPER_HANDOFF_READY: NO", body)
        self.assertIn("What failed:\nA required GitHub check is missing or stale.", body)
        self.assertIn("Why:\nThe required check `pr-qa / Pull Request Quality Assurance` is missing or stale.", body)
        self.assertIn("What to do:\nRestore the required workflow/check context or rerun checks so the exact required context reports.", body)
        self.assertIn("Technical details:\n- pr-qa / Pull Request Quality Assurance", body)

    def test_pr_status_comment_gate_c_uses_owner_login_only(self) -> None:
        engine = load_engine_module()
        report = self.status_report(
            "FAIL",
            "main",
            "staging",
            [{"gate": "Review Policy", "status": "FAIL", "blocking": True, "message": "Owner approval required."}],
        )
        awaiting = engine.render_pr_status_comment(
            report,
            self.status_event("developer", base_ref="main", head_ref="staging"),
            self.status_policy(owner="SaurabhVermaIN"),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )
        other_reviewer = engine.render_pr_status_comment(
            report,
            self.status_event("developer", base_ref="main", head_ref="staging"),
            self.status_policy(owner="SaurabhVermaIN"),
            {
                "pull_request": {"mergeable_state": "clean"},
                "reviews": [{"user": {"login": "other-reviewer"}, "state": "APPROVED"}],
            },
        )
        approved = engine.render_pr_status_comment(
            self.status_report("PASS", "main", "staging", []),
            self.status_event("developer", base_ref="main", head_ref="staging"),
            self.status_policy(owner="SaurabhVermaIN"),
            {
                "pull_request": {"mergeable_state": "clean"},
                "reviews": [{"user": {"login": "SaurabhVermaIN"}, "state": "APPROVED"}],
            },
        )

        self.assertIn("STATUS: TECHNICALLY READY", awaiting)
        self.assertIn("SAURABH GATE C APPROVAL REQUIRED: YES", awaiting)
        self.assertIn("STATUS: TECHNICALLY READY", other_reviewer)
        self.assertNotIn("APPROVED BY:", other_reviewer)
        self.assertIn("STATUS: READY FOR GATE C MERGE", approved)
        self.assertIn("APPROVED BY: SaurabhVermaIN", approved)

    def test_pr_status_comment_uses_current_run_json_and_never_renders_ready_for_failed_qa(self) -> None:
        engine = load_engine_module()
        event = self.status_event("developer")
        evidence = {"pull_request": {"mergeable_state": "clean"}, "reviews": []}
        failed = engine.render_pr_status_comment(
            self.status_report("FAIL", "development", "feature/work", [{"gate": "Tests", "status": "FAIL", "blocking": True}]),
            event,
            self.status_policy(),
            evidence,
        )
        passed = engine.render_pr_status_comment(
            self.status_report("PASS", "development", "feature/work", []),
            event,
            self.status_policy(),
            evidence,
        )

        self.assertIn("STATUS: BLOCKED", failed)
        self.assertNotIn("STATUS: READY TO MERGE", failed)
        self.assertIn("STATUS: READY TO MERGE", passed)
        self.assertNotIn("Automated tests failed", passed)

    def test_pr_status_comment_uses_exact_check_context_matching(self) -> None:
        engine = load_engine_module()
        self.assertEqual(
            engine.exact_missing_required_contexts(["pr-qa / Pull Request Quality Assurance"], ["pr-qa / Pull Request Quality Assurance"]),
            [],
        )
        self.assertEqual(
            engine.exact_missing_required_contexts(["pr-qa / Pull Request Quality Assurance"], ["Pull Request Quality Assurance"]),
            ["pr-qa / Pull Request Quality Assurance"],
        )

    def test_pr_status_comment_updates_one_marker_comment_and_collapses_races(self) -> None:
        engine = load_engine_module()
        old = f"{engine.PR_STATUS_COMMENT_MARKER}\nSYNERGIE PR STATUS\n\nSTATUS: BLOCKED\n"
        new = f"{engine.PR_STATUS_COMMENT_MARKER}\nSYNERGIE PR STATUS\n\nSTATUS: READY TO MERGE\n"
        comments = [
            {"id": 10, "created_at": "2026-01-01T00:00:00Z", "body": old},
            {"id": 11, "created_at": "2026-01-01T00:00:01Z", "body": old},
            {"id": 12, "created_at": "2026-01-01T00:00:02Z", "body": "unrelated"},
        ]

        updated = engine.apply_status_comment_update(comments, new)

        marker_comments = [comment for comment in updated if engine.PR_STATUS_COMMENT_MARKER in comment["body"]]
        self.assertEqual(len(marker_comments), 1)
        self.assertEqual(marker_comments[0]["id"], 10)
        self.assertIn("STATUS: READY TO MERGE", marker_comments[0]["body"])

    def test_pr_status_comment_publish_failure_does_not_change_qa_result(self) -> None:
        engine = load_engine_module()
        code = engine.publish_pr_status_comment_cli(
            argparse.Namespace(repo=str(self.tmp), policy=str(ROOT / "policy" / "pr-qa-policy.json"), event_path="", status_json_in="", json_out=""),
            self.status_policy(),
        )
        self.assertEqual(code, 0)

    def test_pr_status_comment_redacts_secret_like_output(self) -> None:
        engine = load_engine_module()
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [{"gate": "Secrets", "status": "FAIL", "blocking": True, "message": "ghp_abcdefghijklmnopqrstuvwxyz123456"}],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )
        self.assertIn("Secret scanning failed", body)
        self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz123456", body)

    def test_pr_status_comment_redacts_secret_shaped_values_in_actionable_output(self) -> None:
        engine = load_engine_module()
        fake_token = "ghp_FAKEtokenForRegressionOnly1234567890"
        body = engine.render_pr_status_comment(
            self.status_report(
                "FAIL",
                "development",
                "feature/work",
                [
                    {
                        "gate": "Secrets",
                        "status": "FAIL",
                        "blocking": True,
                        "message": f"Potential token detected: {fake_token}",
                        "details": [
                            "config/example.php:27",
                            f"token = {fake_token}",
                        ],
                    }
                ],
            ),
            self.status_event("developer"),
            self.status_policy(),
            {"pull_request": {"mergeable_state": "clean"}, "reviews": []},
        )

        self.assertIn("What failed:\nSecrets", body)
        self.assertIn("Why:\nPR-QA detected a possible committed secret.", body)
        self.assertIn("Remove the committed secret or unsafe secret-bearing file.", body)
        self.assertIn("Technical details:\n- config/example.php:27", body)
        self.assertNotIn(fake_token, body)
        self.assertIn("[REDACTED]", body)

    def test_persistent_data_safety_fails_new_writable_path_without_declaration(self) -> None:
        repo, base = self.init_repo("persistent-data-undeclared")
        self.write(repo / "app" / "Upload.php", "<?php\nfile_put_contents('assets/uploads/photo.jpg', $body);\n")
        self.commit(repo, "feat: add upload writer")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "FAIL")
        self.assertIn("DEVELOPER_DECLARATION", report)
        self.assertIn("assets/uploads/photo.jpg", report)

    def test_persistent_data_safety_ignores_framework_identifiers_and_messages(self) -> None:
        repo, base = self.init_repo("persistent-data-framework-identifiers")
        self.write(
            repo / ".github" / "synergie-governance.yml",
            self.persistent_data_manifest(
                """persistent_data:
  - application_path: application/cache
    classification: DISPOSABLE
  - application_path: application/logs
    classification: DISPOSABLE
"""
            ),
        )
        self.write(
            repo / "system" / "core" / "Output.php",
            """<?php
$config['cache_path'] = '';
$cache_path = APPPATH.'cache/';
log_message('error', "Unable to write cache file: ".$cache_path);
log_message('debug', "Cache file written: ".$cache_path);
$this->config->item('log_path');
$this->upload_path = '';
""",
        )
        self.commit(repo, "feat: add CodeIgniter cache implementation")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "PASS")

    def test_persistent_data_safety_blocks_undeclared_framework_concatenated_path(self) -> None:
        repo, base = self.init_repo("persistent-data-framework-real-path")
        self.write(repo / "system" / "core" / "Output.php", "<?php\n$cache_path = APPPATH.'private-cache/';\n")
        self.commit(repo, "feat: add undeclared CodeIgniter cache path")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "FAIL")
        self.assertIn("application/private-cache", report)

    def test_persistent_data_safety_blocks_undeclared_bare_write_path(self) -> None:
        repo, base = self.init_repo("persistent-data-bare-write-path")
        self.write(repo / "app" / "Upload.php", "<?php\nmkdir('uploads');\n")
        self.commit(repo, "feat: add undeclared upload directory")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "FAIL")
        self.assertIn("`uploads`", report)

    def test_persistent_data_safety_blocks_undeclared_bare_assigned_path(self) -> None:
        repo, base = self.init_repo("persistent-data-bare-assigned-path")
        self.write(repo / "app" / "Cache.php", "<?php\n$cache_path = 'cache';\n")
        self.commit(repo, "feat: assign undeclared cache directory")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "FAIL")
        self.assertIn("`cache`", report)

    def test_persistent_data_safety_passes_complete_persistent_declaration(self) -> None:
        repo, base = self.init_repo("persistent-data-complete")
        self.write(repo / ".github" / "synergie-governance.yml", self.persistent_data_manifest())
        self.write(repo / "app" / "Upload.php", "<?php\nfile_put_contents('assets/uploads/photo.jpg', $body);\n")
        self.commit(repo, "feat: declare upload persistence")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "PASS")
        persistent_result = next(result for result in report_json["results"] if result["gate"] == "Persistent Data Safety")
        details = "\n".join(persistent_result["details"])
        self.assertIn("DEVOPS_PERSISTENCE_DECLARED", details)
        self.assertIn("BACKUP_DECLARED", details)
        self.assertIn("ROLLBACK_DECLARED", details)
        self.assertNotIn("LIVE_PERSISTENCE_" + "VERIFIED", details)

    def test_persistent_data_safety_passes_disposable_writable_path(self) -> None:
        repo, base = self.init_repo("persistent-data-disposable")
        self.write(
            repo / ".github" / "synergie-governance.yml",
            self.persistent_data_manifest(
                """persistent_data:
  - application_path: storage/logs
    classification: DISPOSABLE
"""
            ),
        )
        self.write(repo / "app" / "Logger.php", "<?php\nfile_put_contents('storage/logs/app.log', 'ok');\n")
        self.commit(repo, "feat: classify disposable runtime logs")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "PASS")
        persistent_result = next(result for result in report_json["results"] if result["gate"] == "Persistent Data Safety")
        self.assertIn("DEVELOPER_DECLARATION", "\n".join(persistent_result["details"]))

    def test_persistent_data_safety_fails_persistent_mapping_inside_disposable_release(self) -> None:
        repo, base = self.init_repo("persistent-data-unsafe-mapping")
        self.write(
            repo / ".github" / "synergie-governance.yml",
            self.persistent_data_manifest(
                """persistent_data:
  - application_path: assets/uploads
    classification: PERSISTENT
    physical_path: releases/current/assets/uploads
    persistence_mechanism: symlink
    backup_reference: docs/backup.md
    rollback_reference: docs/rollback.md
"""
            ),
        )
        self.commit(repo, "ci: declare unsafe persistent mapping")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "FAIL")
        self.assertIn("maps inside declared disposable release content", report)

    def test_persistent_data_safety_fails_destructive_deployment_target(self) -> None:
        repo, base = self.init_repo("persistent-data-destructive-deploy")
        self.write(repo / ".github" / "synergie-governance.yml", self.persistent_data_manifest())
        self.write(repo / "deploy" / "release.sh", "#!/usr/bin/env bash\nrm -rf shared/assets/uploads\n")
        self.commit(repo, "ci: add destructive deploy command")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "FAIL")
        self.assertIn("destructively targets declared persistent path", report)

    def test_persistent_data_safety_skips_unrelated_feature_pr(self) -> None:
        repo, base = self.init_repo("persistent-data-unrelated")
        self.write(repo / "app" / "Feature.php", "<?php\nreturn 'feature';\n")
        self.commit(repo, "feat: add unrelated feature")

        code, report, report_json, _ = self.run_engine_with_artifacts(repo, base, static_only=True)

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "SKIP")

    def test_baseline_persistence_ignores_only_exact_inherited_minified_token(self) -> None:
        repo, base = self.init_repo("baseline-inherited-minified-persistence-token")
        self.write(repo / ".github" / "synergie-governance.yml", self.persistent_data_manifest())
        self.write(repo / "assets" / "vendor.min.js", 'function file_put_contents(){return "cache/generated.bin";}\n')
        self.commit(repo, "chore: import approved legacy baseline")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=source,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            static_only=True,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "WARNING")
        self.assertIn("INHERITED_BASELINE", report)

    def test_exact_baseline_uses_bounded_current_tree_secret_scan(self) -> None:
        repo, base = self.init_repo("baseline-bounded-current-tree-secret-scan")
        self.write(repo / "assets" / "approved.min.js", "const approved = true;\n")
        self.commit(repo, "chore: import approved legacy baseline")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        fake_gitleaks = self.bin / "gitleaks"
        fake_gitleaks.write_text(
            """#!/usr/bin/env bash
args="$*"
case "$args" in *"--no-git"*) ;; *) echo "missing --no-git" >&2; exit 1;; esac
case "$args" in *"--timeout 120"*) ;; *) echo "missing bounded timeout" >&2; exit 1;; esac
case "$args" in *"--log-opts"*) echo "unexpected history scan" >&2; exit 1;; esac
exit 0
""",
            encoding="utf-8",
        )
        fake_gitleaks.chmod(0o755)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=source,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            static_only=True,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "PASS")
        self.assertTrue(
            any(
                result["gate"] == "Secrets"
                and "bounded current-tree scan passed" in result["message"]
                for result in report_json["results"]
            )
        )

    def test_modified_baseline_sha_does_not_use_approved_tree_secret_scan(self) -> None:
        repo, base = self.init_repo("baseline-modified-sha-secret-scan")
        self.write(repo / "assets" / "approved.min.js", "const approved = true;\n")
        self.commit(repo, "chore: import approved legacy baseline")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        self.write(repo / "assets" / "new.js", "const changed = true;\n")
        self.commit(repo, "feat: modify content after baseline approval")
        fake_gitleaks = self.bin / "gitleaks"
        fake_gitleaks.write_text(
            """#!/usr/bin/env bash
args="$*"
case "$args" in *"--no-git"*) echo "unexpected approved-tree scan" >&2; exit 1;; esac
case "$args" in *"--log-opts"*) exit 0;; *) echo "missing history scan" >&2; exit 1;; esac
""",
            encoding="utf-8",
        )
        fake_gitleaks.chmod(0o755)

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            static_only=True,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Baseline Alignment"], "FAIL")
        self.assertNotIn("bounded current-tree scan passed", report)

    def test_exact_baseline_reuses_only_exact_approved_blob_fallback_classification(self) -> None:
        repo, base = self.init_repo("baseline-exact-blob-fallback-cache")
        approved = repo / "assets" / "approved.min.js"
        self.write(approved, 'const password = "legacy-example-value";\n')
        self.commit(repo, "chore: import approved legacy baseline")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        policy_data = json.loads(policy.read_text(encoding="utf-8"))
        policy_data["one_time_baseline_alignment"]["relaxations"].append("exact_approved_blob_fallback_cache")
        policy.write_text(json.dumps(policy_data, indent=2) + "\n", encoding="utf-8")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=source,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            static_only=True,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "PASS")

        self.write(approved, 'const password = "new-real-secret-value";\n')
        self.commit(repo, "feat: modify approved blob with a new secret")
        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            static_only=True,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Secrets"], "FAIL")
        self.assertIn("generic credential assignment", report)

    def test_baseline_persistence_blocks_modified_minified_token(self) -> None:
        repo, base = self.init_repo("baseline-modified-minified-persistence-token")
        self.write(repo / ".github" / "synergie-governance.yml", self.persistent_data_manifest())
        self.write(repo / "assets" / "vendor.min.js", 'function file_put_contents(){return "cache/original.bin";}\n')
        self.commit(repo, "chore: import approved legacy baseline")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        self.write(repo / "assets" / "vendor.min.js", 'function file_put_contents(){return "cache/modified.bin";}\n')
        self.commit(repo, "feat: modify writable token after approval")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            static_only=True,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Persistent Data Safety"], "FAIL")
        self.assertIn("cache/modified.bin", report)

    def test_baseline_binary_pattern_requires_exact_approved_source_blob(self) -> None:
        repo, base = self.init_repo("baseline-binary-pattern")
        font = repo / "assets" / "fonts" / "legacy.woff"
        font.parent.mkdir(parents=True, exist_ok=True)
        font.write_bytes(b"\x00approved-legacy-font")
        self.commit(repo, "chore: import approved legacy font")
        source = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        policy = self.baseline_policy_for(base_sha=base, head_sha=source, minimum_changed_files=1)
        policy_data = json.loads(policy.read_text(encoding="utf-8"))
        policy_data["one_time_baseline_alignment"]["binary_assets"] = {
            "safe_patterns": ["assets/**/*.woff"],
            "max_file_bytes": 1024,
        }
        policy.write_text(json.dumps(policy_data, indent=2) + "\n", encoding="utf-8")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            head_sha=source,
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            static_only=True,
        )

        self.assertEqual(code, 0, report)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Integrity"], "WARNING")
        font.write_bytes(b"\x00modified-after-approval")
        self.commit(repo, "feat: modify binary after approval")

        code, report, report_json, _ = self.run_engine_with_artifacts(
            repo,
            base,
            base_ref="main",
            head_ref="release/production-baseline-alignment-20260812",
            repository="Synergie-ITCI/telemedicine-backend",
            baseline_alignment=True,
            body_extra=self.baseline_marker(),
            policy_path=policy,
            static_only=True,
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(report_json["summary"]["gate_statuses"]["Repository Integrity"], "FAIL")

    def test_archived_rc99_jkcement_baseline_is_exact_and_time_limited(self) -> None:
        archived = self.git(ROOT, "show", "pr-qa-v1-rc99:policy/pr-qa-policy.json")
        self.assertEqual(archived.returncode, 0, archived.stderr)
        policy = json.loads(archived.stdout)
        baseline = policy["one_time_baseline_alignment"]

        self.assertEqual(baseline["repository"], "Synergie-ITCI/jkcementypsscholarship")
        self.assertEqual(baseline["base_ref"], "main")
        self.assertEqual(baseline["head_ref"], "staging")
        self.assertEqual(baseline["expected_base_sha"], "284bf644d39ffd63ee66891ced7960d011a532bf")
        self.assertEqual(baseline["expected_head_sha"], "93cda06cab5d5566cdba49bf9cebb394de0479d7")
        self.assertEqual(baseline["expires_after"], "2026-09-08T07:07:34Z")
        self.assertNotIn("confirmed_secret", baseline["relaxations"])
        self.assertIn("exact_approved_tree_secret_scan", baseline["relaxations"])
        self.assertIn("exact_approved_blob_fallback_cache", baseline["relaxations"])
        self.assertIn("exact_gitleaks_fingerprint_allowlist", baseline["relaxations"])
        self.assertEqual(len(baseline["gitleaks_allowlist"]), 2)
        self.assertEqual(
            [item.get("line_sha256") for item in baseline["gitleaks_allowlist"]],
            [
                "5c510f5dd0f712be94bbfcb5ec165afae01af6468c1c917def14aba05e8bc3ac",
                "dae34c7feda68314f58baeb34f30027796f2f1297d1c9698aeddbee2134089fc",
            ],
        )
        self.assertEqual(len(baseline["static_executable_assets"]["safe_paths"]), 4)
        self.assertEqual(len(baseline["fallback_secret_allowlist"]), 1)
        self.assertEqual(
            baseline["fallback_secret_allowlist"][0]["line_sha256"],
            "4a01300547d4e0a68131d3c63d60d3a80316dafeeb723afd5ca12c6cef978893",
        )

    def override_digest(self, record: dict) -> str:
        payload = {key: value for key, value in record.items() if key != "record_sha256"}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def git(self, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, check=False)

    def attach_origin_with_staging(self, repo: Path, name: str) -> None:
        remote = self.tmp / name
        self.git(repo, "init", "-q", "--bare", str(remote))
        self.git(repo, "remote", "add", "origin", str(remote))
        self.git(repo, "push", "-q", "origin", "staging")
        self.git(repo, "fetch", "-q", "origin", "staging")

    def attach_origin_with_main_and_staging(self, repo: Path, name: str) -> None:
        remote = self.tmp / name
        self.git(repo, "init", "-q", "--bare", str(remote))
        self.git(repo, "remote", "add", "origin", str(remote))
        self.git(repo, "push", "-q", "origin", "main")
        self.git(repo, "push", "-q", "origin", "staging")
        self.git(repo, "fetch", "-q", "origin", "main", "staging")

    def attach_origin_with_development_and_staging(self, repo: Path, name: str) -> None:
        remote = self.tmp / name
        self.git(repo, "init", "-q", "--bare", str(remote))
        self.git(repo, "remote", "add", "origin", str(remote))
        self.git(repo, "push", "-q", "origin", "development")
        self.git(repo, "push", "-q", "origin", "staging")
        self.git(repo, "fetch", "-q", "origin", "development", "staging")

    def attach_origin_with_development_and_main(self, repo: Path, name: str) -> None:
        remote = self.tmp / name
        self.git(repo, "init", "-q", "--bare", str(remote))
        self.git(repo, "remote", "add", "origin", str(remote))
        self.git(repo, "push", "-q", "origin", "development")
        self.git(repo, "push", "-q", "origin", "main")
        self.git(repo, "fetch", "-q", "origin", "development", "main")

    def development_staging_alignment_repo(self, name: str) -> tuple[Path, str, str, str, str]:
        repo, base = self.init_repo(name, profile="framework")
        self.git(repo, "checkout", "-q", "-b", "development", base)
        self.write(repo / "app" / "ExistingDevelopment.php", "<?php\nreturn 'first';\n")
        self.commit(repo, "feat: add first development content")
        self.git(repo, "checkout", "-q", "-b", "feature/historical-merge", base)
        self.write(repo / "app" / "MergedFeature.php", "<?php\nreturn 'second';\n")
        self.commit(repo, "feat: add historically merged feature")
        self.git(repo, "checkout", "-q", "development")
        self.git(repo, "merge", "--no-ff", "-m", "feat: merge historical feature", "feature/historical-merge")
        historical_merge = self.git(repo, "rev-parse", "development").stdout.strip()
        development_sha = historical_merge

        self.git(repo, "checkout", "-q", "-b", "staging", base)
        self.write(repo / "app" / "ExistingDevelopment.php", "<?php\nreturn 'first';\n")
        self.write(repo / "app" / "MergedFeature.php", "<?php\nreturn 'second';\n")
        self.commit(repo, "feat: add equivalent staged application content")
        staging_sha = self.git(repo, "rev-parse", "staging").stdout.strip()
        self.assertEqual(self.git(repo, "rev-parse", "development^{tree}").stdout.strip(), self.git(repo, "rev-parse", "staging^{tree}").stdout.strip())

        self.attach_origin_with_development_and_staging(repo, f"{name}-origin.git")
        self.git(repo, "checkout", "-q", "-b", "chore/align-development-into-staging", "staging")
        self.git(repo, "merge", "--no-ff", "-m", "chore: align development into staging", "development")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        return repo, staging_sha, development_sha, historical_merge, alignment_sha

    def main_development_alignment_repo(self, name: str) -> tuple[Path, str, str, str]:
        repo, base = self.init_repo(name, profile="framework")
        self.git(repo, "checkout", "-q", "-B", "development", base)
        self.write(repo / "app" / "ExistingApplication.php", "<?php\nreturn 'shared';\n")
        self.commit(repo, "feat: add development application content")
        development_sha = self.git(repo, "rev-parse", "development").stdout.strip()

        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "app" / "ExistingApplication.php", "<?php\nreturn 'shared';\n")
        self.commit(repo, "feat: add equivalent main application content")
        main_sha = self.git(repo, "rev-parse", "main").stdout.strip()
        self.assertEqual(self.git(repo, "rev-parse", "development^{tree}").stdout.strip(), self.git(repo, "rev-parse", "main^{tree}").stdout.strip())

        self.attach_origin_with_development_and_main(repo, f"{name}-origin.git")
        self.git(repo, "checkout", "-q", "-b", "chore/align-main-into-development", "development")
        self.git(repo, "merge", "--no-ff", "-m", "chore: align main into development", "main")
        alignment_sha = self.git(repo, "rev-parse", "HEAD").stdout.strip()
        return repo, development_sha, main_sha, alignment_sha

    def main_development_direct_main_alignment_repo(self, name: str) -> tuple[Path, str, str]:
        repo, base = self.init_repo(name, profile="framework")
        self.git(repo, "checkout", "-q", "-B", "development", base)
        self.write(repo / "app" / "ExistingApplication.php", "<?php\nreturn 'shared';\n")
        self.commit(repo, "feat: add development application content")
        development_sha = self.git(repo, "rev-parse", "development").stdout.strip()

        self.git(repo, "checkout", "-q", "-B", "main", base)
        self.write(repo / "app" / "ExistingApplication.php", "<?php\nreturn 'shared';\n")
        self.commit(repo, "feat: add equivalent main application content")
        self.git(repo, "checkout", "-q", "-b", "history/first-main-merge")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "chore: governed main history one")
        self.git(repo, "checkout", "-q", "main")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: merge governed main history one", "history/first-main-merge")
        self.git(repo, "checkout", "-q", "-b", "history/second-main-merge")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "chore: governed main history two")
        self.git(repo, "checkout", "-q", "main")
        self.git(repo, "merge", "--no-ff", "-s", "ours", "-m", "chore: merge governed main history two", "history/second-main-merge")
        main_sha = self.git(repo, "rev-parse", "main").stdout.strip()
        self.assertEqual(self.git(repo, "rev-parse", "development^{tree}").stdout.strip(), self.git(repo, "rev-parse", "main^{tree}").stdout.strip())

        self.attach_origin_with_development_and_main(repo, f"{name}-origin.git")
        return repo, development_sha, main_sha

    def install_fake_node_audit(self) -> None:
        fake_npm = self.bin / "npm"
        fake_npm.write_text(
            """#!/usr/bin/env python3
import json
import pathlib
import sys

package = json.loads(pathlib.Path("package.json").read_text())
dependencies = package.get("dependencies", {})
vulnerabilities = {}
if "legacy-bad" in dependencies:
    vulnerabilities["legacy-bad"] = {
        "severity": "high",
        "range": "<2.0.0",
        "via": [{"source": 1, "name": "legacy-bad", "title": "legacy vulnerable dependency", "severity": "high", "range": "<2.0.0"}],
    }
if "new-bad" in dependencies:
    vulnerabilities["new-bad"] = {
        "severity": "high",
        "range": "<2.0.0",
        "via": [{"source": 2, "name": "new-bad", "title": "new vulnerable dependency", "severity": "high", "range": "<2.0.0"}],
    }
if sys.argv[1:2] == ["audit"]:
    print(json.dumps({"metadata": {"vulnerabilities": {"high": len(vulnerabilities), "critical": 0}}, "vulnerabilities": vulnerabilities}))
    sys.exit(1 if vulnerabilities else 0)
sys.exit(0)
""",
            encoding="utf-8",
        )
        fake_npm.chmod(0o755)

    def run_promotion_preflight(self, workflow_name: str, base_ref: str, head_ref: str) -> subprocess.CompletedProcess[str]:
        workflow = (ROOT / ".github" / "workflows" / workflow_name).read_text(encoding="utf-8")
        marker = "python3 - <<'PY'"
        payload = workflow.split(marker, 1)[1].split("\n          PY", 1)[0].lstrip("\n")
        script = "\n".join(line[10:] if line.startswith("          ") else line for line in payload.splitlines())
        env = dict(self.env)
        env.update(
            {
                "EVENT_NAME": "pull_request",
                "BASE_REF": base_ref,
                "HEAD_REF": head_ref,
                "GOVERNANCE_CONFIG_PATH": ".github/synergie-governance.yml",
                "REQUIRE_GOVERNANCE_CONFIG": "false",
                "ENFORCE_PROMOTION_PATH": "true",
            }
        )
        if workflow_name == "synergie-quality-gate.yml":
            env.update(
                {
                    "DEVELOPMENT_BRANCH": "development",
                    "STAGING_BRANCH": "staging",
                    "ALLOWED_STAGING_SOURCES": "development",
                }
            )
        else:
            env.update(
                {
                    "PRODUCTION_BRANCH": "main",
                    "ALLOWED_PRODUCTION_SOURCES": "staging",
                    "REQUIRE_ROLLBACK_EVIDENCE": "false",
                    "ROLLBACK_EVIDENCE_PATHS": "docs/rollback.md",
                }
            )
        return subprocess.run(
            ["python3", "-"],
            cwd=self.tmp,
            env=env,
            input=script,
            text=True,
            capture_output=True,
            check=False,
        )

    def commit(self, repo: Path, message: str) -> None:
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-q", "-m", message)

    def large_package_lock(self, entries: int = 1200, lockfile_version: object = 3) -> str:
        packages = {"": {"name": "fixture", "version": "1.0.0"}}
        for index in range(entries):
            packages[f"node_modules/pkg-{index:04d}"] = {
                "version": "1.0.0",
                "resolved": f"https://registry.npmjs.org/pkg-{index:04d}/-/pkg-{index:04d}-1.0.0.tgz",
                "integrity": "sha512-test",
            }
        return json.dumps({"lockfileVersion": lockfile_version, "packages": packages}, indent=2) + "\n"

    def write(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write_bytes(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def status_report(self, result: str, base_ref: str, head_ref: str, results: list[dict]) -> dict:
        return {
            "summary": {
                "overall_result": result,
                "base_ref": base_ref,
                "head_ref": head_ref,
                "gate_statuses": {},
            },
            "results": results,
        }

    def status_event(self, author: str, *, base_ref: str = "development", head_ref: str = "feature/work") -> dict:
        return {
            "pull_request": {
                "number": 123,
                "user": {"login": author},
                "base": {"ref": base_ref},
                "head": {"ref": head_ref},
            }
        }

    def status_policy(self, *, owner: str = "SaurabhVermaIN") -> dict:
        return {
            "version": 1,
            "defaults": {},
            "governance": {
                "review_policy": {
                    "owner_review_exception": {
                        "github_login": owner,
                    }
                }
            },
        }

    def base_config(self, *, profile: str = "application") -> str:
        return f"""version: 1
repository:
  profile: {profile}
  criticality: medium
gates:
  repository_hygiene: true
  formatting: true
  lint: true
  build: true
  tests: true
  git_validation: true
  secrets: true
  dependencies: true
  licence: true
  deployment_safety: true
  persistent_data_safety: true
  database_safety: true
  documentation: true
  protected_resources: true
  advisory_review: true
  risk: true
  evidence: true
"""

    def persistent_data_manifest(self, persistent_data: str = "") -> str:
        return """application: Persistent Data Fixture
stack: php
branches:
  feature_pattern: feature/*
  development: development
  staging: staging
  production: main
quality_checks:
  pr_qa: true
  secret_scan: true
  security_scan: true
deployment:
  staging_environment: staging
  production_environment: production
  deployment_mechanism: github-actions-ssm
  rollback_required: true
  disposable_release_paths:
    - releases/current
""" + (
            persistent_data
            or """persistent_data:
  - application_path: assets/uploads
    classification: PERSISTENT
    physical_path: shared/assets/uploads
    persistence_mechanism: symlink
    backup_reference: docs/backup.md
    rollback_reference: docs/rollback.md
"""
        )


if __name__ == "__main__":
    unittest.main()
