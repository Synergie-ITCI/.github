"""Newest result on the exact commit; safe app replacement; the promoted commit is the tested one."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_release_run as base  # noqa: E402
import release_approve as approve  # noqa: E402
import release_override as authority  # noqa: E402
import release_run as run  # noqa: E402

HEAD, OLD = "a" * 40, "b" * 40


def check(number, conclusion, sha=HEAD, status="completed", name="pr-qa"):
    return {"id": number, "name": name, "head_sha": sha, "status": status, "conclusion": conclusion}


class Checks:
    def __init__(self, runs, required=("pr-qa",)):
        self.runs, self.required = runs, required

    def call(self, path, body=None, method=None):
        if path.startswith("pulls?"):
            return [{"number": 1}]
        if path == "rules/branches/main":
            return [{"type": "required_status_checks", "parameters": {
                "required_status_checks": [{"context": name} for name in self.required]}}]
        assert path.startswith(f"commits/{HEAD}/check-runs?filter=all&"), path
        page = int(path.rsplit("=", 1)[1])
        return {"check_runs": self.runs[(page - 1) * 100:page * 100]}


class ExactHeadCheckTests(unittest.TestCase):
    def problems(self, *runs, **kwargs):
        return approve.readiness(Checks(list(runs), **kwargs), "Synergie-ITCI/saksham", HEAD)

    def test_old_failure_does_not_outrank_the_latest_pass_in_any_order(self):
        old, new = check(1, "failure"), check(2, "success")
        for runs in ((old, new), (new, old)):
            self.assertEqual(self.problems(*runs), [])

    def test_old_pass_does_not_outrank_the_latest_failure_or_unfinished_run(self):
        for latest in (check(2, "failure"), check(2, None, status="queued"),
                       check(2, None, status="in_progress"), check(2, "cancelled")):
            for runs in ((check(1, "success"), latest), (latest, check(1, "success"))):
                self.assertEqual(self.problems(*runs), ["required check not passed yet: pr-qa"])

    def test_missing_check_and_result_for_another_commit_are_not_a_pass(self):
        for runs in ((), (check(1, "success", name="other"),), (check(1, "success", sha=OLD),)):
            self.assertEqual(self.problems(*runs), ["required check not passed yet: pr-qa"])

    def test_no_known_required_check_is_not_ready(self):
        self.assertEqual(self.problems(check(1, "success"), required=()), ["no required checks are known for main"])

    def test_the_latest_run_is_found_beyond_the_first_page(self):
        runs = [check(1, "failure")] + [check(n, "success", name=f"x{n}") for n in range(2, 101)]
        self.assertEqual(self.problems(*runs, check(500, "success")), [])


class SubsequentPromotionTests(base.ReleaseTests):
    """A first promotion followed by a normal one, through the real engine."""

    def test_second_release_promotes_exactly_its_own_commit(self):
        for number, text in enumerate(("v2", "v3"), 1):
            sha, digest = self.stage({"index.php": text})
            self.assertEqual(self.approve(f"{sha}:{digest}"), "deployed")
            self.assertEqual((self.live(), self.api.merged[-1], len(self.api.merged)), (sha, sha, number))


# Only the one test above is new; the inherited scenarios already run in test_release_run.
for _name in [n for n in dir(base.ReleaseTests) if n.startswith("test_")]:
    setattr(SubsequentPromotionTests, _name, None)


class InstallerTests(unittest.TestCase):
    """Runs the real install script in throwaway folders; only osacompile is a stand-in."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name).resolve()
        self.destination = self.top / "Library" / "Approval"
        self.app = self.top / "Applications" / "Approve for Production.app"
        self.app.parent.mkdir()
        self.bin = self.top / "bin"
        self.bin.mkdir()
        self.stub("osacompile", 'mkdir -p "$2" && echo new > "$2/marker"')

    def stub(self, name, body):
        (self.bin / name).write_text(f"#!/bin/sh\n{body}\n")
        (self.bin / name).chmod(0o755)

    def working_installation(self):
        for folder in (self.destination, self.app):
            folder.mkdir(parents=True)
            (folder / "marker").write_text("working")

    def install(self, source=base.ROOT):
        script = approve.install_command(source, self.destination, self.app, owner=None)
        return subprocess.run(["sh", "-c", script], capture_output=True, text=True,
                              env=dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}"))

    def assert_working_copy_untouched(self):
        for folder in (self.destination, self.app):
            self.assertEqual((folder / "marker").read_text(), "working")
        self.assert_no_leftovers()

    def assert_no_leftovers(self):
        left = {p.name for p in self.destination.parent.iterdir()} - {"Approval"}
        self.assertEqual(left, set())

    def assert_replaced(self):
        for name in approve.FILES:
            self.assertEqual((self.destination / name).read_bytes(), (base.ROOT / name).read_bytes())
        self.assertFalse((self.destination / "marker").exists())
        self.assertEqual((self.app / "marker").read_text(), "new\n")
        self.assert_no_leftovers()

    def test_first_installation_and_update(self):
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assert_replaced()
        (self.destination / "marker").write_text("working")
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assert_replaced()

    def test_failed_build_leaves_the_working_app(self):
        self.working_installation()
        self.stub("osacompile", "exit 1")
        self.assertNotEqual(self.install().returncode, 0)
        self.assert_working_copy_untouched()

    def test_incomplete_source_leaves_the_working_app(self):
        self.working_installation()
        self.assertNotEqual(self.install(self.top / "nowhere").returncode, 0)
        self.assert_working_copy_untouched()

    def test_replacement_that_cannot_run_is_never_switched_in(self):
        self.working_installation()
        source = self.top / "source"
        for name in approve.FILES:
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_bytes((base.ROOT / name).read_bytes())
        (source / "policy" / "release-applications.json").write_text("{broken")
        self.assertNotEqual(self.install(source).returncode, 0)
        self.assert_working_copy_untouched()

    def test_failure_or_signal_during_the_switch_restores_the_working_app(self):
        # mv stand-in: fail, or interrupt the installer, when the new app is moved into place.
        for failure in ("exit 1", "kill -TERM $PPID; exit 1"):
            with self.subTest(failure):
                if not self.destination.exists():
                    self.working_installation()
                self.stub("mv", f'case "$1" in */.incoming/*.app) {failure} ;; esac\nexec /bin/mv "$@"')
                self.assertNotEqual(self.install().returncode, 0)
                self.assert_working_copy_untouched()

    def test_failed_check_after_the_switch_restores_the_working_app(self):
        self.working_installation()
        self.stub("mv", '/bin/mv "$@" || exit 1\n'
                        'case "$1" in */.incoming/*.app) rm -f ' + f"'{self.destination}'"
                        '/tools/release_run.py ;; esac')
        self.assertNotEqual(self.install().returncode, 0)
        self.assert_working_copy_untouched()

    def test_a_killed_update_is_put_back_by_the_next_run(self):
        previous = self.destination.parent / ".previous" / "Approval"
        previous.mkdir(parents=True)
        (previous / "marker").write_text("working")
        self.app.mkdir()
        (self.app / "marker").write_text("working")
        self.stub("osacompile", "exit 1")
        self.assertNotEqual(self.install().returncode, 0)
        self.assert_working_copy_untouched()

    def test_install_reads_the_source_only_as_the_owner_and_never_from_it_as_administrator(self):
        seen = {}

        def administrator(command, **kwargs):
            script = command[-1]
            seen["script"], seen["cwd"] = script, kwargs.get("cwd")
            # The staged folder still exists while the privileged step runs.
            staged = [line.split()[1] for line in script.splitlines() if line.startswith("cp ")]
            seen["staged"] = {Path(path).read_bytes() for path in staged}
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.object(approve.subprocess, "run", administrator):
            self.assertEqual(approve.install(), 0)
        self.assertNotIn(str(base.ROOT), seen["script"])
        self.assertEqual(seen["cwd"], "/")
        self.assertIn("cp /private/tmp/synergie-approval-", seen["script"])
        self.assertEqual(seen["staged"], {(base.ROOT / name).read_bytes() for name in approve.FILES})
        self.assertEqual(seen["script"].count("shasum -a 256 -c"), len(approve.FILES))

    def test_unreadable_source_stops_before_asking_for_the_password(self):
        with mock.patch.object(approve, "stage_source", side_effect=PermissionError("Operation not permitted")), \
                mock.patch.object(approve.subprocess, "run") as administrator, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(approve.install(), 1)
        administrator.assert_not_called()

    def test_staged_file_changed_after_reading_is_never_switched_in(self):
        self.working_installation()
        staged = self.top / "staged"
        digests = approve.stage_source(base.ROOT, staged)
        script = approve.install_command(staged, self.destination, self.app, owner=None, digests=digests)

        def run_script():
            return subprocess.run(["sh", "-c", script], capture_output=True,
                                  env=dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}"))

        original = (staged / "tools" / "release_run.py").read_bytes()
        (staged / "tools" / "release_run.py").write_bytes(original + b"# changed\n")
        self.assertNotEqual(run_script().returncode, 0)
        self.assert_working_copy_untouched()
        (staged / "tools" / "release_run.py").write_bytes(original)
        self.assertEqual(run_script().returncode, 0)
        self.assert_replaced()

    def test_new_code_is_checked_as_the_owner_not_as_root(self):
        script = approve.install_command(base.ROOT, user="owner name")
        checks = [line for line in script.splitlines() if "--self-check" in line]
        self.assertEqual(len(checks), 2)
        self.assertTrue(all(line.startswith("sudo -u 'owner name' /usr/bin/python3 -I -B ") for line in checks))
        self.assertIn("chown -R root:wheel", script)


class PromotedCommitTests(unittest.TestCase):
    """Runs the caller template's own commit selection against a real repository."""

    TEMPLATES = ("vlsipl", "muskaan", "castrol", "myscholar")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        top = Path(temp.name)
        self.origin, self.work, self.runner = top / "origin", top / "work", top / "runner"
        self.origin.mkdir()
        self.git(self.origin, "init", "-q", "--bare", "-b", "main")
        self.git(top, "clone", "-q", str(self.origin), str(self.work))
        self.main = self.commit("main")  # the previous release: it has no tests yet
        self.candidate = self.commit("staging", "tests/new_test.php")

    def git(self, where, *args):
        return subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               *args], capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, branch, name="index.php"):
        self.git(self.work, "checkout", "-q", "-B", branch)
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(path.read_text() + "x" if path.exists() else "x")
        self.git(self.work, "add", "-A")
        self.git(self.work, "commit", "-qm", "change")
        self.git(self.work, "push", "-q", "origin", branch)
        return self.git(self.work, "rev-parse", "HEAD")

    def script(self, name):
        text = (base.ROOT / "examples" / f"synergie-release-{name}-caller.yml").read_text()
        step = text.split("- name: Select the exact commit being released\n", 1)[1]
        body = step.split("        run: |\n", 1)[1].split("      - uses:", 1)[0]
        return textwrap.dedent(body)

    def select(self, name, event, sha, authorization=""):
        subprocess.run(["rm", "-rf", str(self.runner)], check=True)
        self.git(self.work, "clone", "-q", "-b", "staging", str(self.origin), str(self.runner))
        done = subprocess.run(["bash", "-c", self.script(name)], cwd=self.runner, capture_output=True, text=True,
                              env=dict(os.environ, GITHUB_EVENT_NAME=event, GITHUB_SHA=sha,
                                       AUTHORIZATION=authorization))
        return done.returncode, self.git(self.runner, "rev-parse", "HEAD")

    def approval(self, sha):
        return authority.pack(json.dumps({"commit": sha}), "signature checked by the release job")

    def test_production_tests_the_approved_commit_not_stale_main(self):
        for name in self.TEMPLATES:
            with self.subTest(name):
                # workflow_dispatch from main: GITHUB_SHA is the old main.
                self.assertEqual(self.select(name, "workflow_dispatch", self.main, self.approval(self.candidate)),
                                 (0, self.candidate))
                self.assertTrue((self.runner / "tests" / "new_test.php").is_file())

    def test_a_later_staging_commit_does_not_replace_the_approved_one(self):
        later = self.commit("staging")
        self.assertEqual(self.select("vlsipl", "workflow_dispatch", self.main, self.approval(self.candidate)),
                         (0, self.candidate))
        self.assertEqual(self.select("vlsipl", "push", later), (0, later))

    def test_a_commit_outside_staging_and_main_or_an_unreadable_value_stops(self):
        self.git(self.work, "checkout", "-q", "-B", "other", "main")
        elsewhere = self.commit("other", "other.php")
        for value in (self.approval(elsewhere), self.approval("main"), "not-an-authorization", ""):
            with self.subTest(value[:20]):
                self.assertNotEqual(self.select("vlsipl", "workflow_dispatch", self.main, value)[0], 0)

    def test_every_caller_with_application_tests_selects_the_commit_before_testing(self):
        found = []
        for path in (base.ROOT / "examples").glob("synergie-release-*-caller.yml"):
            text = path.read_text()
            if "  tests:\n" in text:
                name = path.name.split("-")[2]
                found.append(name)
                self.assertLess(text.index("git checkout --quiet --detach"), text.index("php-version"))
                self.assertEqual(self.script(name), self.script("vlsipl"))
                self.assertIn("  release:\n    needs: tests\n", text)
        self.assertEqual(sorted(found), sorted(self.TEMPLATES))


if __name__ == "__main__":
    unittest.main()
