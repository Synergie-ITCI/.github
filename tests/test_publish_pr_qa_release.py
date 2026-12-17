"""Fail-closed checks for the single-command exact-tag release helper."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
release = SourceFileLoader(
    "publish_pr_qa_release", str(ROOT / "scripts/publish-pr-qa-release")
).load_module()


def ruleset(*, organization: bool = False) -> dict:
    conditions = {"ref_name": {"include": ["refs/tags/pr-qa-v1-rc192"], "exclude": []}}
    if organization:
        conditions["repository_name"] = {"include": [".github"], "exclude": [], "protected": False}
    return {
        "id": 42,
        "target": "tag",
        "enforcement": "active",
        "conditions": conditions,
        "bypass_actors": [],
        "rules": [{"type": "update"}, {"type": "deletion"}],
        "updated_at": "2026-10-19T10:39:14.856+05:30",
    }


def wildcard_ruleset(*, organization: bool = False) -> dict:
    result = ruleset(organization=organization)
    result["id"] = 25061784
    result["updated_at"] = "2026-10-14T08:49:05.354+01:00"
    result["conditions"]["ref_name"]["include"] = ["refs/tags/pr-qa-v1-rc*"]
    return result


class PublishReleaseTests(unittest.TestCase):
    def test_rc569_wrong_source_recovery_preserves_evidence_and_publishes_once(self) -> None:
        name = "pr-qa-v1-rc569"
        commit = "64f38b46239f8c5f2bb0efce0478c6630fd2184a"
        wrong_commit = "eddc191834ab6167aa966ab8a47925a6db08f204"
        wrong_ref = f"refs/heads/pr-qa-release-source/{name}"
        corrected_branch = f"pr-qa-release-source/{name}-authorized-64f38b4"
        corrected_ref = f"refs/heads/{corrected_branch}"
        protection = ("2026-10-14T08:49:05.354+01:00", "wildcard_namespace")
        corrected = False
        remote_tag = None
        local_tag_message = None
        pushes = []
        dispatches = []
        wrong_run_id = 50063280117

        def fake_command(*args, **_kwargs):
            nonlocal corrected, remote_tag, local_tag_message
            result = lambda value="", rc=0, err="": subprocess.CompletedProcess(args, rc, value, err)
            if args == ("git", "remote", "get-url", "origin"):
                return result(release.ORIGIN + "\n")
            if args == ("git", "status", "--porcelain"):
                return result()
            if args == ("git", "branch", "--show-current"):
                return result("main\n")
            if args in (("git", "rev-parse", "HEAD"), ("git", "rev-parse", "refs/remotes/origin/main")):
                return result("c" * 40 + "\n")
            if args == ("git", "ls-remote", "origin", wrong_ref):
                return result(wrong_commit + "\t" + wrong_ref + "\n")
            if args == ("git", "ls-remote", "origin", corrected_ref):
                return result(commit + "\t" + corrected_ref + "\n" if corrected else "")
            if args == ("gh", "api", f"repos/{release.REPOSITORY}/git/ref/tags/{name}"):
                return result(rc=1, err="gh: Not Found (HTTP 404)")
            if args == ("git", "show-ref", "--verify", f"refs/tags/{name}"):
                return result(rc=1)
            if args == ("python3", "pr-qa/release_pin.py", "--resolve-active"):
                return result("Resolved active release pr-qa-v1-rc568 at " + "b" * 40 + "\n")
            if args == ("true",):
                return result()
            if args == ("git", "push", "origin", f"{commit}:{corrected_ref}"):
                corrected = True
                pushes.append(args)
                return result()
            if len(args) >= 3 and args[:3] == ("git", "tag", "-a"):
                local_tag_message = Path(args[args.index("-F") + 1]).read_text()
                return result()
            if args == ("git", "rev-parse", f"refs/tags/{name}"):
                return result("t" * 40 + "\n")
            if args == ("git", "cat-file", "-t", f"refs/tags/{name}"):
                return result("tag\n")
            if args == ("git", "rev-parse", f"refs/tags/{name}^{{commit}}"):
                return result(commit + "\n")
            if args == ("git", "cat-file", "-p", f"refs/tags/{name}"):
                return result("object " + commit + "\n\n" + local_tag_message)
            if args == ("git", "push", "origin", f"refs/tags/{name}:refs/tags/{name}"):
                remote_tag = "t" * 40
                pushes.append(args)
                return result()
            raise AssertionError(args)

        def fake_api(path):
            if path == "user":
                return {"login": "SaurabhVermaIN"}
            if path == f"repos/{release.REPOSITORY}/git/matching-refs/tags/pr-qa-v1-rc":
                return [{"ref": "refs/tags/pr-qa-v1-rc568"}]
            raise AssertionError(path)

        def fake_provenance(_release, _commit, _actor, branch):
            return {"id": wrong_run_id if branch == wrong_ref.removeprefix("refs/heads/") else 50063300000}

        with patch.object(release, "command", side_effect=fake_command), \
             patch.object(release, "api", side_effect=fake_api), \
             patch.object(release, "verify_source_on_main"), \
             patch.object(release, "verify_protection", return_value=protection), \
             patch.object(release, "completed_provenance", side_effect=fake_provenance), \
             patch.object(release, "remote_tag_object", side_effect=lambda _: remote_tag), \
             patch.object(release, "ensure_local_active_tag"), \
             patch.object(release, "preflight_command", return_value=["true"]), \
             patch.object(release, "dispatch_provenance", side_effect=lambda *a, **k: dispatches.append((a, k))), \
             patch.object(release, "wait_for_provenance_run", return_value={"id": 50063300000}), \
             patch.object(release, "verify_release_provenance"), \
             patch.object(release, "recover_published") as verified:
            release.recover_unpublished_rc569_wrong_source(check_only=True)
            self.assertEqual(pushes, [])
            self.assertEqual(dispatches, [])
            wrong_run_id = 1
            with self.assertRaisesRegex(ValueError, "wrong-source provenance differs"):
                release.recover_unpublished_rc569_wrong_source(check_only=False)
            self.assertEqual(pushes, [])
            wrong_run_id = 50063280117
            release.recover_unpublished_rc569_wrong_source(check_only=False)
            self.assertEqual(len(dispatches), 1)
            self.assertEqual(len(pushes), 2)
            verified.assert_called_once_with(name, commit, 25061784)
            with self.assertRaisesRegex(ValueError, "already exists"):
                release.recover_unpublished_rc569_wrong_source(check_only=False)
            self.assertEqual(len(dispatches), 1)

    def test_rc527_interrupted_pre_push_recovery_is_exact_and_single_use(self) -> None:
        name = "pr-qa-v1-rc527"
        commit = "22a571223ee33f8c386bc808576a5e7ca6e63604"
        tag_object = "4c049c6e4ea5057d1cbd7234888fd860af44fac2"
        branch = f"refs/heads/pr-qa-release-source/{name}"
        protection = ("2026-10-14T08:49:05.354+01:00", "wildcard_namespace")
        expected = release.annotation(name, commit, 25061784, protection[0], 47302648478, protection[1])
        pushes: list[tuple[str, ...]] = []
        published = False

        def command(*args, **_kwargs):
            nonlocal published
            values = {
                ("git", "remote", "get-url", "origin"): release.ORIGIN + "\n",
                ("git", "status", "--porcelain"): "",
                ("git", "branch", "--show-current"): "main\n",
                ("git", "rev-parse", "HEAD"): "c" * 40 + "\n",
                ("git", "rev-parse", "refs/remotes/origin/main"): "c" * 40 + "\n",
                ("git", "rev-parse", f"refs/tags/{name}"): tag_object + "\n",
                ("git", "cat-file", "-t", f"refs/tags/{name}"): "tag\n",
                ("git", "rev-parse", f"refs/tags/{name}^{{commit}}"): commit + "\n",
                ("git", "cat-file", "-p", f"refs/tags/{name}"): "tag header\n\n" + expected,
                ("git", "ls-remote", "origin", branch): f"{commit}\t{branch}\n",
                ("python3", "pr-qa/release_pin.py", "--resolve-active"):
                    "Resolved active release pr-qa-v1-rc526 at fc9e26f976ae7d57ec0918431a515a6fabf118bb\n",
                ("python3", "noop"): "",
            }
            if args == ("gh", "api", f"repos/{release.REPOSITORY}/git/ref/tags/{name}"):
                return subprocess.CompletedProcess(args, 1, "", "gh: Not Found (HTTP 404)")
            if args == ("git", "push", "origin", f"refs/tags/{name}:refs/tags/{name}"):
                pushes.append(args)
                published = True
                return subprocess.CompletedProcess(args, 0, "", "")
            if args not in values:
                self.fail(f"unexpected command: {args}")
            return subprocess.CompletedProcess(args, 0, values[args], "")

        with patch.object(release, "command", side_effect=command), \
             patch.object(release, "api", return_value={"login": "SaurabhVermaIN"}), \
             patch.object(release, "verify_source_on_main"), \
             patch.object(release, "verify_protection", return_value=protection), \
             patch.object(release, "remote_tag_object", side_effect=lambda _: tag_object if published else None), \
             patch.object(release, "completed_provenance", return_value={"id": 47302648478}), \
             patch.object(release, "preflight_command", return_value=["python3", "noop"]), \
             patch.object(release, "recover_published") as verified:
            release.recover_unpublished_rc527(check_only=True)
            self.assertEqual(pushes, [])
            release.recover_unpublished_rc527(check_only=False)
            self.assertEqual(len(pushes), 1)
            verified.assert_called_once_with(name, commit, 25061784)
            with self.assertRaisesRegex(ValueError, "already exists remotely"):
                release.recover_unpublished_rc527(check_only=False)
            self.assertEqual(len(pushes), 1)

    def test_rc404_failed_push_recovery_is_exact_and_single_use(self) -> None:
        name = "pr-qa-v1-rc404"
        commit = "48e74d0f6e9d82b7cd04e1063b42bbd84c70f118"
        tag_object = "53bfe5241c83a62e5424c400edf97ff614e490ce"
        branch = f"refs/heads/pr-qa-release-source/{name}"
        protection = ("2026-10-14T08:49:05.354+01:00", "wildcard_namespace")
        expected = release.annotation(name, commit, 25061784, protection[0], 45459967385, protection[1])
        pushes: list[tuple[str, ...]] = []
        published = False

        def command(*args, **_kwargs):
            nonlocal published
            if args == ("git", "remote", "get-url", "origin"):
                return subprocess.CompletedProcess(args, 0, release.ORIGIN + "\n", "")
            if args == ("git", "status", "--porcelain"):
                return subprocess.CompletedProcess(args, 0, "", "")
            if args == ("git", "branch", "--show-current"):
                return subprocess.CompletedProcess(args, 0, "main\n", "")
            if args in (("git", "rev-parse", "HEAD"), ("git", "rev-parse", "refs/remotes/origin/main")):
                return subprocess.CompletedProcess(args, 0, "c" * 40 + "\n", "")
            if args == ("gh", "api", f"repos/{release.REPOSITORY}/git/ref/tags/{name}"):
                return subprocess.CompletedProcess(args, 1, "", "gh: Not Found (HTTP 404)")
            if args == ("git", "rev-parse", f"refs/tags/{name}"):
                return subprocess.CompletedProcess(args, 0, tag_object + "\n", "")
            if args == ("git", "cat-file", "-t", f"refs/tags/{name}"):
                return subprocess.CompletedProcess(args, 0, "tag\n", "")
            if args == ("git", "rev-parse", f"refs/tags/{name}^{{commit}}"):
                return subprocess.CompletedProcess(args, 0, commit + "\n", "")
            if args == ("git", "cat-file", "-p", f"refs/tags/{name}"):
                return subprocess.CompletedProcess(args, 0, "tag header\n\n" + expected, "")
            if args == ("git", "ls-remote", "origin", branch):
                return subprocess.CompletedProcess(args, 0, f"{commit}\t{branch}\n", "")
            if args == ("python3", "pr-qa/release_pin.py", "--resolve-active"):
                return subprocess.CompletedProcess(args, 0,
                    "Resolved active release pr-qa-v1-rc403 at 4e3b070d76b97e7bd8d9abb099deec8236f3fd33\n", "")
            if args == ("python3", "noop"):
                return subprocess.CompletedProcess(args, 0, "", "")
            if args == ("git", "push", "origin", f"refs/tags/{name}:refs/tags/{name}"):
                pushes.append(args)
                published = True
                return subprocess.CompletedProcess(args, 0, "", "")
            self.fail(f"unexpected command: {args}")

        def remote(_name):
            return tag_object if published else None

        with patch.object(release, "command", side_effect=command), \
             patch.object(release, "api", return_value={"login": "SaurabhVermaIN"}), \
             patch.object(release, "verify_source_on_main"), \
             patch.object(release, "verify_protection", return_value=protection), \
             patch.object(release, "remote_tag_object", side_effect=remote), \
             patch.object(release, "completed_provenance", return_value={"id": 45459967385}), \
             patch.object(release, "preflight_command", return_value=["python3", "noop"]) as preflight, \
             patch.object(release, "recover_published") as verified:
            release.recover_unpublished_rc404(check_only=True)
            self.assertEqual(pushes, [])
            preflight.assert_called_with("pr-qa-v1-rc403", "4e3b070d76b97e7bd8d9abb099deec8236f3fd33", True)
            release.recover_unpublished_rc404(check_only=False)
            self.assertEqual(len(pushes), 1)
            verified.assert_called_once_with(name, commit, 25061784)
            with self.assertRaisesRegex(ValueError, "already exists remotely"):
                release.recover_unpublished_rc404(check_only=False)
            self.assertEqual(len(pushes), 1)

    def test_approved_wildcard_and_legacy_exact_remain_distinct(self) -> None:
        self.assertEqual(release.validate_protection(
            "pr-qa-v1-rc219", 25061784,
            wildcard_ruleset(organization=True), wildcard_ruleset(),
        ), ("2026-10-14T08:49:05.354+01:00", "wildcard_namespace"))
        self.assertEqual(release.validate_protection(
            "pr-qa-v1-rc192", 42, ruleset(organization=True), ruleset(),
        )[1], "legacy_exact")
        evidence = json.loads(release.annotation(
            "pr-qa-v1-rc219", "a" * 40, 25061784,
            "2026-10-14T08:49:05.354+01:00", 123, "wildcard_namespace",
        ).split("\n", 1)[1])
        self.assertEqual(evidence["protection_mode"], "wildcard_namespace")

    def test_wildcard_rejects_changed_or_insufficient_protection(self) -> None:
        for field, value in (
            ("id", 1), ("updated_at", "changed"), ("target", "branch"),
            ("enforcement", "evaluate"), ("bypass_actors", [{"actor_id": 1}]),
            ("rules", [{"type": "update"}]),
            ("rules", [{"type": "update"}, {"type": "deletion"}, {"type": "creation"}]),
        ):
            with self.subTest(field=field, value=value):
                org, repo = wildcard_ruleset(organization=True), wildcard_ruleset()
                repo[field] = value
                with self.assertRaises(ValueError):
                    release.validate_protection("pr-qa-v1-rc219", 25061784, org, repo)
        for field, value in (
            ("repository_name", {"include": ["other"], "exclude": [], "protected": False}),
            ("ref_name", {"include": ["refs/tags/*"], "exclude": []}),
        ):
            with self.subTest(field=field):
                org = wildcard_ruleset(organization=True)
                org["conditions"][field] = value
                with self.assertRaises(ValueError):
                    release.validate_protection("pr-qa-v1-rc219", 25061784, org, wildcard_ruleset())
        with self.assertRaises(ValueError):
            release.validate_protection("other-v1", 25061784,
                                        wildcard_ruleset(organization=True), wildcard_ruleset())

    def test_wildcard_api_evidence_unavailable_fails_closed(self) -> None:
        with patch.object(release, "api", side_effect=ValueError("GitHub API unavailable")):
            with self.assertRaisesRegex(ValueError, "GitHub API unavailable"):
                release.verify_protection("pr-qa-v1-rc219", 25061784)

    def test_only_exact_source_provenance_defers_duplicate_compatibility(self) -> None:
        checked = release.preflight_command("pr-qa-v1-rc215", "a" * 40, True)
        publishing = release.preflight_command("pr-qa-v1-rc215", "a" * 40, False)
        self.assertNotIn("--compatibility-via-provenance", checked)
        self.assertEqual(publishing[:-1], checked)
        self.assertEqual(publishing[-1], "--compatibility-via-provenance")

    def test_lost_tag_push_acknowledgement_verifies_without_mutation(self) -> None:
        name, commit, tag_object = "pr-qa-v1-rc291", "a" * 40, "b" * 40
        calls = []

        def command(*args, **_kwargs):
            calls.append(args)
            if args == ("git", "remote", "get-url", "origin"):
                return subprocess.CompletedProcess(args, 0, release.ORIGIN + "\n", "")
            if args == ("git", "status", "--porcelain"):
                return subprocess.CompletedProcess(args, 0, "", "")
            if args == ("git", "rev-parse", "--verify", f"refs/tags/{name}"):
                return subprocess.CompletedProcess(args, 0, tag_object + "\n", "")
            self.fail(f"unexpected command: {args}")

        ref = {"ref": f"refs/tags/{name}", "object": {"type": "tag", "sha": tag_object}}
        with patch.object(release, "command", side_effect=command), \
             patch.object(release, "api", return_value=ref), \
             patch.object(release, "remote_tag_object", return_value=tag_object), \
             patch.object(release, "evidence_from_annotated_tag", return_value={
                 "commit": commit, "ruleset_id": 25061784,
             }), \
             patch.object(release, "verify_bound_release") as verify:
            release.recover_published(name, commit, 25061784)
            verify.assert_called_once()
        self.assertFalse(any(args[:2] == ("git", "push") for args in calls))

        with patch.object(release, "command", side_effect=command), \
             patch.object(release, "api", return_value=ref), \
             patch.object(release, "remote_tag_object", return_value="c" * 40), \
             patch.object(release, "verify_bound_release") as verify:
            with self.assertRaisesRegex(ValueError, "differs across GitHub reads"):
                release.recover_published(name, commit, 25061784)
            verify.assert_not_called()

    def test_missing_active_tag_is_fetched_exactly_without_replacing_mismatch(self) -> None:
        tag, commit, tag_object = "pr-qa-v1-rc286", "a" * 40, "b" * 40
        ref = f"refs/tags/{tag}"
        calls = []
        present = False

        def command(*args, **_kwargs):
            nonlocal present
            calls.append(args)
            if args == ("git", "rev-parse", "--verify", ref):
                return subprocess.CompletedProcess(args, 0 if present else 1,
                                                   tag_object + "\n" if present else "", "")
            if args == ("git", "fetch", "--no-tags", "origin", f"{ref}:{ref}"):
                present = True
                return subprocess.CompletedProcess(args, 0, "", "")
            if args == ("git", "cat-file", "-t", ref):
                return subprocess.CompletedProcess(args, 0, "tag\n", "")
            if args == ("git", "rev-parse", f"{ref}^{{commit}}"):
                return subprocess.CompletedProcess(args, 0, commit + "\n", "")
            self.fail(f"unexpected command: {args}")

        with patch.object(release, "remote_tag_object", return_value=tag_object), \
             patch.object(release, "command", side_effect=command):
            release.ensure_local_active_tag(tag, commit)
            self.assertIn(("git", "fetch", "--no-tags", "origin", f"{ref}:{ref}"), calls)
            calls.clear()
            release.ensure_local_active_tag(tag, commit)
            self.assertFalse(any(args[:2] == ("git", "fetch") for args in calls))

        with patch.object(release, "remote_tag_object", return_value="c" * 40), \
             patch.object(release, "command", side_effect=command):
            calls.clear()
            with self.assertRaisesRegex(ValueError, "tag object differs"):
                release.ensure_local_active_tag(tag, commit)
            self.assertFalse(any(args[:2] == ("git", "fetch") for args in calls))

        with patch.object(release, "remote_tag_object", return_value=None), \
             patch.object(release, "command", side_effect=command):
            calls.clear()
            with self.assertRaisesRegex(ValueError, "unavailable remotely"):
                release.ensure_local_active_tag(tag, commit)
            self.assertEqual(calls, [])

    def test_active_tag_mismatch_stops_before_release_preflight(self) -> None:
        release_name, commit = "pr-qa-v1-rc285", "a" * 40
        candidate = "pr-qa-v1-rc286"
        calls = []

        def command(*args, **_kwargs):
            calls.append(args)
            if args == ("python3", "pr-qa/release_pin.py", "--resolve-active"):
                return subprocess.CompletedProcess(args, 0,
                    f"Resolved active release {release_name} at {commit}\n", "")
            self.fail(f"preflight or publication ran after tag mismatch: {args}")

        with patch("sys.argv", ["publish-pr-qa-release", "--release", candidate,
                                "--commit", "c" * 40, "--ruleset-id", "25061784",
                                "--check-only"]), \
             patch.object(release, "verify_source", return_value="SaurabhVermaIN"), \
             patch.object(release, "verify_protection", return_value=("timestamp", "wildcard_namespace")), \
             patch.object(release, "ensure_local_active_tag", side_effect=ValueError("tag object differs")), \
             patch.object(release, "command", side_effect=command):
            with self.assertRaisesRegex(ValueError, "tag object differs"):
                release.main()
        self.assertEqual(calls, [("python3", "pr-qa/release_pin.py", "--resolve-active")])

    def test_active_tag_fetch_works_against_local_git_remote(self) -> None:
        tag = "pr-qa-v1-rc286"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, checkout = root / "remote.git", root / "checkout"
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
            checkout.mkdir()

            def git(*args: str) -> str:
                result = subprocess.run(["git", *args], cwd=checkout, check=True,
                                        capture_output=True, text=True)
                return result.stdout.strip()

            git("init", "-q")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "commit", "--allow-empty", "-qm", "source")
            commit = git("rev-parse", "HEAD")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "tag", "-a", "-m", "verified", tag)
            tag_object = git("rev-parse", f"refs/tags/{tag}")
            git("remote", "add", "origin", str(remote))
            git("push", "-q", "origin", f"refs/tags/{tag}")
            git("tag", "-d", tag)

            with patch.object(release, "ROOT", checkout):
                release.ensure_local_active_tag(tag, commit)
                self.assertEqual(git("rev-parse", f"refs/tags/{tag}"), tag_object)
                self.assertEqual(git("rev-parse", f"refs/tags/{tag}^{{commit}}"), commit)

    def test_provenance_dispatch_pins_older_source_without_touching_main(self) -> None:
        selected = "a" * 40
        branch = "pr-qa-release-source/pr-qa-v1-rc192"
        calls = []

        def command(*args, **_kwargs):
            calls.append(args)
            if args[:3] == ("git", "ls-remote", "origin"):
                return subprocess.CompletedProcess(args, 0, "" if len(calls) == 1 else f"{selected}\trefs/heads/{branch}\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")

        with patch.object(release, "command", side_effect=command):
            self.assertEqual(release.provenance_branch("pr-qa-v1-rc192", selected), (branch, False))
        self.assertIn(("git", "push", "origin", f"{selected}:refs/heads/{branch}"), calls)
        with patch.object(release, "command", return_value=subprocess.CompletedProcess([], 0, f"{selected}\trefs/heads/{branch}\n", "")):
            self.assertEqual(release.provenance_branch("pr-qa-v1-rc192", selected), (branch, True))
        with patch.object(release, "command", return_value=subprocess.CompletedProcess([], 0, f"{'b' * 40}\trefs/heads/{branch}\n", "")):
            with self.assertRaisesRegex(ValueError, "differs from approved commit"):
                release.provenance_branch("pr-qa-v1-rc192", selected)

    def test_interrupted_publication_reuses_only_exact_successful_provenance(self) -> None:
        name, commit, actor = "pr-qa-v1-rc192", "a" * 40, "SaurabhVermaIN"
        branch = f"pr-qa-release-source/{name}"
        run = {
            "id": 123, "display_title": f"PR-QA release {name} @ {commit}",
            "head_sha": commit, "event": "workflow_dispatch",
            "head_branch": branch,
            "path": ".github/workflows/pr-qa-release.yml", "run_attempt": 1,
            "actor": {"login": actor}, "created_at": "2026-10-19T12:00:01Z",
        }
        with patch.object(release, "api", side_effect=lambda path: (
            {"workflow_runs": [run]} if "/runs?" in path else
            {**run, "status": "completed", "conclusion": "success"}
        )):
            self.assertEqual(release.completed_provenance(name, commit, actor, branch)["id"], 123)
        for change in ({"conclusion": "failure"}, {"status": "in_progress"},
                       {"head_sha": "b" * 40}, {"run_attempt": 2},
                       {"head_branch": "other"}):
            with self.subTest(change=change), patch.object(release, "api", side_effect=lambda path: (
                {"workflow_runs": [run]} if "/runs?" in path else
                {**run, "status": "completed", "conclusion": "success", **change}
            )):
                with self.assertRaisesRegex(ValueError, "incomplete, failed, or changed"):
                    release.completed_provenance(name, commit, actor, branch)
        with patch.object(release, "api", return_value={"workflow_runs": [run, {**run, "id": 124}]}):
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                release.completed_provenance(name, commit, actor, branch)
        with patch.object(release, "api", return_value={"workflow_runs": []}):
            with self.assertRaisesRegex(ValueError, "without matching provenance"):
                release.completed_provenance(name, commit, actor, branch)

    def test_selected_source_survives_unrelated_protected_main_merge(self) -> None:
        selected, newer = "a" * 40, "b" * 40
        rules = [{"type": "pull_request"}, {"type": "required_status_checks", "parameters": {
            "required_status_checks": [
                {"context": "pr-qa / Pull Request Quality Assurance"},
            ]}}]

        def api(path):
            if path.endswith("/git/ref/heads/main"):
                return {"object": {"sha": newer}}
            if path.endswith("/rules/branches/main"):
                return rules
            self.fail(f"unexpected API query: {path}")

        def command(*args, **_kwargs):
            if args[:2] == ("git", "fetch"):
                return subprocess.CompletedProcess(args, 0, "", "")
            if args == ("git", "rev-parse", "refs/remotes/origin/main"):
                return subprocess.CompletedProcess(args, 0, newer + "\n", "")
            if args == ("git", "rev-list", "--first-parent", newer):
                return subprocess.CompletedProcess(args, 0, f"{newer}\n{selected}\n", "")
            self.fail(f"unexpected command: {args}")

        with patch.object(release, "api", side_effect=api), patch.object(release, "command", side_effect=command):
            release.verify_source_on_main(selected)
            with patch.object(release, "command", side_effect=lambda *args, **kwargs: (
                subprocess.CompletedProcess(args, 0, newer + "\n", "")
                if args == ("git", "rev-list", "--first-parent", newer)
                else command(*args, **kwargs)
            )):
                with self.assertRaisesRegex(ValueError, "not on protected main first-parent"):
                    release.verify_source_on_main(selected)
            rules.pop()
            with self.assertRaisesRegex(ValueError, "required PR-QA check changed"):
                release.verify_source_on_main(selected)

    def test_exact_ruleset_and_annotation(self) -> None:
        self.assertEqual(
            release.validate_ruleset("pr-qa-v1-rc192", 42, ruleset(organization=True), ruleset()),
            "2026-10-19T10:39:14.856+05:30",
        )
        message = release.annotation("pr-qa-v1-rc192", "a" * 40, 42, "raw timestamp", 123)
        header, payload = message.split("\n", 1)
        self.assertEqual(header, release.EVIDENCE_HEADER)
        self.assertEqual(json.loads(payload), {
            "release": "pr-qa-v1-rc192", "commit": "a" * 40,
            "ruleset_id": 42, "ruleset_updated_at": "raw timestamp",
            "bypass_actors": [], "protection_mode": "legacy_exact",
            "release_workflow_run_id": 123,
        })
        self.assertFalse(message.endswith("\n"))

    def test_complete_rc191_annotation_matches_published_tag(self) -> None:
        expected = (
            "SYNERGIE_PR_QA_RELEASE_EVIDENCE_V1\n"
            '{"release":"pr-qa-v1-rc191","commit":"186c1b10d20e249caf0c473f5d7239c31f4d3110",'
            '"ruleset_id":25373314,"ruleset_updated_at":"2026-10-19T10:39:14.856+05:30",'
            '"bypass_actors":[],"protection_mode":"legacy_exact","release_workflow_run_id":39204389576}'
        )
        self.assertEqual(release.annotation(
            "pr-qa-v1-rc191", "186c1b10d20e249caf0c473f5d7239c31f4d3110",
            25373314, "2026-10-19T10:39:14.856+05:30", 39204389576,
        ), expected)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def git(*args: str) -> bytes:
                return subprocess.run(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                    cwd=root, check=True, capture_output=True,
                ).stdout
            git("init", "-q")
            git("commit", "--allow-empty", "-qm", "base")
            (root / "message").write_text(expected, encoding="utf-8")
            git("tag", "-a", "--cleanup=verbatim", "candidate", "-F", "message")
            self.assertEqual(git("cat-file", "-p", "refs/tags/candidate").split(b"\n\n", 1)[1],
                             expected.encode("utf-8"))

    def test_ruleset_security_failures(self) -> None:
        for repository_name in (
            {"include": [".github"], "exclude": [], "protected": True},
            {"include": ["other"], "exclude": [], "protected": False},
            {"include": [".github"], "exclude": []},
        ):
            with self.subTest(repository_name=repository_name):
                org = ruleset(organization=True)
                org["conditions"]["repository_name"] = repository_name
                with self.assertRaisesRegex(ValueError, "scoped only to the central repository"):
                    release.validate_ruleset("pr-qa-v1-rc192", 42, org, ruleset())
        for field, value in (
            ("id", 43), ("target", "branch"), ("enforcement", "disabled"),
            ("bypass_actors", [{"actor_id": 1}]),
            ("rules", [{"type": "update"}]),
            ("rules", [{"type": "update"}, {"type": "deletion"}, {"type": "creation"}]),
            ("updated_at", "different"),
        ):
            with self.subTest(field=field, value=value):
                org, repo = ruleset(organization=True), ruleset()
                repo[field] = value
                with self.assertRaises(ValueError):
                    release.validate_ruleset("pr-qa-v1-rc192", 42, org, repo)
        for field, value in (
            ("repository_name", {"include": ["*"], "exclude": []}),
            ("ref_name", {"include": ["refs/tags/pr-qa-v1-rc*"], "exclude": []}),
        ):
            with self.subTest(field=field):
                org = ruleset(organization=True)
                org["conditions"][field] = value
                with self.assertRaises(ValueError):
                    release.validate_ruleset("pr-qa-v1-rc192", 42, org, ruleset())

    def test_next_release_rejects_missing_history(self) -> None:
        self.assertEqual(release.next_release([
            {"ref": "refs/tags/pr-qa-v1-rc190"},
            {"ref": "refs/tags/pr-qa-v1-rc191"},
        ]), "pr-qa-v1-rc192")
        with self.assertRaises(ValueError):
            release.next_release([])

    def test_provenance_run_identity_and_ambiguity(self) -> None:
        started = datetime(2026, 10, 19, 12, tzinfo=timezone.utc)
        valid = {
            "id": 123, "display_title": f"PR-QA release pr-qa-v1-rc192 @ {'a' * 40}",
            "head_sha": "a" * 40, "event": "workflow_dispatch",
            "path": ".github/workflows/pr-qa-release.yml", "run_attempt": 1,
            "actor": {"login": "SaurabhVermaIN"}, "created_at": "2026-10-19T12:00:01Z",
        }
        self.assertEqual(release.matching_run([valid], "pr-qa-v1-rc192", "a" * 40,
                                              "SaurabhVermaIN", started)["id"], 123)
        for change in ({"head_sha": "b" * 40}, {"event": "push"},
                       {"path": ".github/workflows/other.yml"}, {"run_attempt": 2},
                       {"display_title": "different release"},
                       {"actor": {"login": "other"}}, {"created_at": "2026-10-19T11:59:59Z"}):
            with self.subTest(change=change):
                self.assertIsNone(release.matching_run([{**valid, **change}],
                                                        "pr-qa-v1-rc192", "a" * 40,
                                                        "SaurabhVermaIN", started))
        with self.assertRaises(ValueError):
            release.matching_run([valid, {**valid, "id": 124}], "pr-qa-v1-rc192",
                                 "a" * 40, "SaurabhVermaIN", started)

    def test_delayed_provenance_visibility_and_failed_runs(self) -> None:
        started = datetime(2026, 10, 19, 12, tzinfo=timezone.utc)
        valid = {
            "id": 123, "display_title": f"PR-QA release pr-qa-v1-rc192 @ {'a' * 40}",
            "head_sha": "a" * 40, "event": "workflow_dispatch",
            "path": ".github/workflows/pr-qa-release.yml", "run_attempt": 1,
            "actor": {"login": "SaurabhVermaIN"}, "created_at": "2026-10-19T12:00:01Z",
        }
        responses = iter([
            {"workflow_runs": []}, {"workflow_runs": [valid]},
            {**valid, "status": "completed", "conclusion": "success"},
        ])
        pauses = []
        paths = []
        def fetch(path):
            paths.append(path)
            return next(responses)
        result = release.wait_for_provenance_run(
            "pr-qa-v1-rc192", "a" * 40, "SaurabhVermaIN", started,
            fetch=fetch, pause=pauses.append, attempts=3,
            branch="pr-qa-release-source/pr-qa-v1-rc192",
        )
        self.assertEqual(result["id"], 123)
        self.assertEqual(pauses, [60])
        self.assertIn("branch=pr-qa-release-source/pr-qa-v1-rc192", paths[0])
        for conclusion in ("failure", "cancelled"):
            with self.subTest(conclusion=conclusion), self.assertRaises(ValueError):
                responses = iter([{"workflow_runs": [valid]},
                                  {**valid, "status": "completed", "conclusion": conclusion}])
                release.wait_for_provenance_run(
                    "pr-qa-v1-rc192", "a" * 40, "SaurabhVermaIN", started,
                    fetch=lambda _path: next(responses), pause=lambda _seconds: None, attempts=1,
                )

    def test_api_failure_and_ambiguous_dispatch_never_retry(self) -> None:
        started = datetime(2026, 10, 19, 12, tzinfo=timezone.utc)
        calls = []
        def unavailable(path: str) -> dict:
            calls.append(path)
            raise ValueError("API unavailable")
        with self.assertRaisesRegex(ValueError, "API unavailable"):
            release.wait_for_provenance_run(
                "pr-qa-v1-rc192", "a" * 40, "SaurabhVermaIN", started,
                fetch=unavailable, pause=lambda _seconds: self.fail("unexpected retry"),
            )
        self.assertEqual(len(calls), 1)
        with patch.object(release, "command", return_value=subprocess.CompletedProcess([], 1)) as run:
            with self.assertRaisesRegex(ValueError, "uncertain"):
                release.dispatch_provenance("pr-qa-v1-rc192", "a" * 40)
            self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
