"""Offline tests: run with  python3 -m unittest test_relctl  from this folder."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
import sys
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import relctl


def quiet(fn, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn(*args)
    return out.getvalue()


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(relctl, "LEDGER", Path(self.tmp.name) / "ledger.jsonl")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_chain_passes_then_detects_edit(self):
        relctl.append("o/r", {"head": "a"}, "claude")
        relctl.append("o/r", {"head": "b"}, "codex")
        self.assertIn("PASS: 2", quiet(relctl.verify_chain))
        text = relctl.LEDGER.read_text().replace('"head": "a"', '"head": "z"')
        relctl.LEDGER.write_text(text)
        with self.assertRaises(SystemExit):
            quiet(relctl.verify_chain)

    def test_removed_line_detected(self):
        for value in "abc":
            relctl.append("o/r", {"head": value}, "claude")
        lines = relctl.LEDGER.read_text().splitlines()
        relctl.LEDGER.write_text(lines[0] + "\n" + lines[2] + "\n")
        with self.assertRaises(SystemExit):
            quiet(relctl.verify_chain)

    def run_qa(self, head, base, checks, release="p1", record=False):
        with mock.patch.object(relctl, "api", return_value={
                "head": {"sha": head}, "base": {"ref": "main"}}), \
             mock.patch.object(relctl, "head_checks", return_value=checks), \
             mock.patch.object(relctl, "branch", return_value={"sha": base}), \
             mock.patch.object(relctl, "required_checks", return_value=["qa"]), \
             mock.patch.object(relctl, "content", return_value=(b"{}", release)):
            return quiet(relctl.qa, "o/r", 1, record, "claude")

    def test_reuse_only_when_nothing_changed(self):
        passing = {"qa": "success"}
        self.assertIn("NOT ESTABLISHED", self.run_qa("h", "b", passing, record=True))
        self.assertIn("REUSE OK", self.run_qa("h", "b", passing))
        self.assertIn("head changed", self.run_qa("h2", "b", passing))
        self.assertIn("base changed", self.run_qa("h", "b2", passing))
        self.assertIn("release_policy changed", self.run_qa("h", "b", passing, release="p2"))
        self.assertIn("required not passing", self.run_qa("h", "b", {"qa": "failure"}))
        self.assertIn("no checks", self.run_qa("h", "b", {}))

    def test_failed_checks_are_not_recorded(self):
        self.run_qa("h", "b", {"qa": "failure"}, record=True)
        self.assertEqual(relctl.entries(), [])


class PreflightTests(unittest.TestCase):
    def test_absent_or_skipped_required_check_is_unmet(self):
        pull = {"number": 1, "draft": True, "head": {"ref": "x", "sha": "a" * 40},
                "base": {"ref": "main"}}
        line = relctl.pull_line(pull, {"pr-qa": "skipped"}, ["qa"])
        self.assertIn("[draft]", line)
        self.assertIn("qa (absent)", line)
        self.assertIn("qa (skipped)", relctl.pull_line(pull, {"qa": "skipped"}, ["qa"]))


class ControlTests(unittest.TestCase):
    def test_tree_diff(self):
        left = {"a": ("1", "m"), "b": ("1", "m"), "c": ("1", "m")}
        right = {"a": ("1", "m"), "b": ("2", "m"), "d": ("1", "m")}
        self.assertEqual(relctl.tree_diff(left, right),
                         [("changed", "b"), ("removed", "c"), ("added", "d")])
        self.assertEqual(relctl.tree_diff(left, left), [])

    def test_owner_gate_never_satisfied_by_tool(self):
        pull = {"number": 1, "base": {"ref": "main"}, "head": {"ref": "staging"}}
        rows = relctl.pr_controls(pull, {"qa": "success"}, ["qa"], [], "t1", "t2")
        self.assertEqual([s for s, t in rows if t.startswith("Gate C")], ["MANDATORY"])

    def test_duplicate_detection(self):
        pull = {"number": 2, "title": "Fix x", "base": {"ref": "main"}, "head": {"sha": "a"}}
        others = [pull,
                  {"number": 3, "title": "fix X ", "base": {"ref": "main"}, "head": {"sha": "b"}},
                  {"number": 4, "title": "Fix x", "base": {"ref": "staging"}, "head": {"sha": "a"}}]
        self.assertEqual([d["number"] for d in relctl.duplicates(pull, others)], [3])

    def test_graph_order_and_expiry(self):
        when = relctl.now()
        done, ready, waiting, expired = relctl.graph_state({}, when)
        self.assertIn("tests", ready)
        self.assertIn("host_preflight", ready)
        self.assertIn("gate_d", waiting)
        fields = {"tests": "1", "dev_sha": "1", "staging_sha": "1", "staging_verified": "1",
                  "approval_expires": "2000-01-01T00:00:00+00:00"}
        done, ready, waiting, expired = relctl.graph_state(fields, when)
        self.assertIn("gate_c", ready)
        self.assertIn("main", waiting)
        self.assertTrue(expired)

    def test_moved_release_tag_fails(self):
        manifest = {"consumer_release_selection": {"default": {"release": "t", "commit": "good"}}}
        with mock.patch.object(relctl, "content",
                               return_value=(json.dumps(manifest).encode(), "s")), \
             mock.patch.object(relctl, "api",
                               return_value={"object": {"type": "commit", "sha": "moved"}}):
            with self.assertRaises(SystemExit):
                quiet(relctl.release_pin, "o/r", False, "claude")


class AskTests(unittest.TestCase):
    def ask(self, gate, fields):
        ledger = [{"repo": "o/r", "fields": f} for f in fields]
        return relctl.gate_request("o/r", gate, "a" * 40, "b" * 40, ledger, relctl.now())

    def test_does_not_ask_twice_or_reuse(self):
        self.assertTrue(self.ask("c", [])[0])
        self.assertFalse(self.ask("c", [{"gate_c": "a" * 40}])[0])
        self.assertTrue(self.ask("c", [{"gate_c": "c" * 40}])[0])
        self.assertIn("not yet used", self.ask("d", [{"gate_d": "a" * 40}])[1])
        self.assertIn("new approval", self.ask("d", [{"gate_d": "a" * 40, "run": "1"}])[1])
        self.assertIn("rollback " + "b" * 40, self.ask("d", [])[1])
        done = [{"deploy_sha": "a" * 40, "gate_c": "confirmed", "run": "9"}]
        self.assertFalse(self.ask("c", done)[0])
        self.assertFalse(self.ask("d", done)[0])

    def render_gate_d(self, repo, registry, ledger=None):
        with mock.patch.object(relctl, "branch", return_value={"sha": "a" * 40}), \
             mock.patch.object(relctl, "api", return_value={"status": "ahead"}), \
             mock.patch.object(relctl, "required_checks", return_value=[]), \
             mock.patch.object(relctl, "head_checks", return_value={}), \
             mock.patch.object(relctl, "entries", return_value=ledger or []), \
             mock.patch.object(relctl, "content", return_value=registry):
            return quiet(relctl.approve_text, repo, "d", "b" * 40)

    def test_registered_application_uses_signed_app_instead_of_chat_gate_d(self):
        registry = (json.dumps({"Synergie-ITCI/myscholar": {"application": "myscholar"}}).encode(), "blob")
        output = self.render_gate_d("Synergie-ITCI/myscholar", registry)
        self.assertIn("signed Approve for Production app", output)
        self.assertNotIn("Ask Saurabh to reply", output)
        self.assertNotIn("Gate D approved: deploy", output)

    def test_unregistered_application_keeps_existing_chat_request(self):
        registry = (json.dumps({"Synergie-ITCI/myscholar": {"application": "myscholar"}}).encode(), "blob")
        output = self.render_gate_d("Synergie-ITCI/other", registry)
        self.assertIn("Ask Saurabh to reply", output)
        self.assertIn("Gate D approved: deploy", output)

    def test_missing_registry_fails_closed(self):
        with self.assertRaisesRegex(SystemExit, "registry unavailable"):
            self.render_gate_d("Synergie-ITCI/myscholar", None)

    def test_local_chat_record_cannot_suppress_signed_app_guidance(self):
        repo = "Synergie-ITCI/myscholar"
        registry = (json.dumps({repo: {"application": "myscholar"}}).encode(), "blob")
        ledger = [{"repo": repo, "fields": {"gate_d": "a" * 40}}]
        output = self.render_gate_d(repo, registry, ledger)
        self.assertIn("signed Approve for Production app", output)
        self.assertNotIn("Gate D is recorded", output)


class MetricsTests(unittest.TestCase):
    def test_counts(self):
        pulls = [{"created_at": "2026-12-04T00:00:00+00:00", "merged_at": "2026-12-04T02:00:00+00:00"},
                 {"created_at": "2026-12-01T00:00:00+00:00", "merged_at": None}]
        runs = [{"name": "qa", "conclusion": "failure", "run_attempt": 1},
                {"name": "qa", "conclusion": "success", "run_attempt": 2}]
        opened, merged, median, flows = relctl.summarize(pulls, runs, "2026-12-04")
        self.assertEqual((opened, merged, median, flows["qa"]), (1, 1, 2.0, (2, 1, 1)))


class ToolBoundaryTests(unittest.TestCase):
    def test_no_github_write_calls(self):
        source = Path(relctl.__file__).read_text()
        self.assertEqual(source.count("subprocess.run("), 1)
        self.assertIn('["gh", "api", path]', source)
        for flag in ('"-X"', '"--method"', '"-f"', '"-F"'):
            self.assertNotIn(flag, source)


if __name__ == "__main__":
    unittest.main()
