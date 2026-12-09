"""The one-action approval: what the owner sees, and what gets signed."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_release_run as base  # noqa: E402
from test_release_run import REPOSITORY, signed  # noqa: E402
import release_approve as approve  # noqa: E402
import release_override as authority  # noqa: E402


class Ui:
    def __init__(self, button, picked=None, reason="urgent fix"):
        self.button, self.picked, self.reason, self.shown, self.buttons = button, picked, reason, "", []

    def ask(self, text, buttons, default=None):
        self.shown, self.buttons = text, buttons
        return self.button if self.button in buttons else None

    def choose(self, prompt, options, many=False):
        return self.picked

    def text(self, prompt):
        return self.reason


def release(**changes):
    value = {"application": "saksham", "repository": REPOSITORY, "sha": "a" * 40, "artifact": "b" * 64,
             "migrations": [], "healthy": True, "changes": ['Fix "the" form'], "problems": []}
    return dict(value, **changes)


class Records:
    """Only what the app reads to find the waiting release."""

    def __init__(self, state="success", produced=None, pulls=True, check="success"):
        candidate = {"repository": REPOSITORY, "sha": "a" * 40, "artifact_sha256": "b" * 64, "migrations": []}
        bot = {"login": "github-actions[bot]"}
        self.items = {"release-staging": [{"id": 1, "sha": "a" * 40, "creator": bot,
                                           "payload": {"candidate": candidate}}],
                      "release-production": [{"id": 2, "sha": "a" * 40, "creator": bot, "payload": {}}]
                      if produced else []}
        self.states = {1: state, 2: produced}
        self.pulls, self.check, self.opened = pulls, check, []

    def pages(self, path):
        return self.items[path.split("=")[1]]

    def call(self, path, body=None, method=None):
        if path == "branches/staging":
            return {"commit": {"sha": "a" * 40}}
        if path.startswith("deployments/"):
            return [{"state": self.states[int(path.split("/")[1])], "created_at": "2026-12-05T10:00:00Z"}]
        if path.startswith("compare/"):
            return {"ahead_by": 1, "commits": [{"commit": {"message": "Fix form\n\nbody"}, "parents": [{}]},
                                               {"commit": {"message": "Merge"}, "parents": [{}, {}]}]}
        if path.startswith("pulls?"):
            return [{"number": 1}] if self.pulls else []
        if path == "pulls":
            self.opened.append(body)
            return {}
        if path == "rules/branches/main":
            return [{"type": "required_status_checks",
                     "parameters": {"required_status_checks": [{"context": "pr-qa"}]}}]
        return {"check_runs": [{"id": 1, "name": "pr-qa", "head_sha": "a" * 40, "status": "completed",
                                "conclusion": self.check}]}


class WaitingReleaseTests(unittest.TestCase):
    def find(self, api):
        return approve.waiting(api, REPOSITORY, "saksham")

    def test_ready_release_is_found_without_the_owner_copying_anything(self):
        found = self.find(Records())
        self.assertEqual((found["sha"], found["artifact"], found["changes"], found["problems"]),
                         ("a" * 40, "b" * 64, ["Fix form"], []))

    def test_released_commit_is_not_offered_again(self):
        self.assertIsNone(self.find(Records(produced="success")))
        self.assertIsNotNone(self.find(Records(produced="failure")))

    def test_what_is_not_ready_is_said(self):
        self.assertIn("health check", self.find(Records(state="failure"))["problems"][0])
        self.assertIn("not passed", self.find(Records(check="failure"))["problems"][0])
        api = Records(pulls=False)
        self.assertIn("just opened", self.find(api)["problems"][0])
        self.assertEqual((api.opened[0]["head"], api.opened[0]["base"]), ("staging", "main"))


class ApprovalExperienceTests(unittest.TestCase):
    def setUp(self):
        base.trust(self)
        self.signed = []

    def sign(self, document):
        self.signed.append(document)
        return signed(self.owner, document)

    def test_one_button_signs_exactly_the_release_shown(self):
        value = approve.decide(Ui(approve.APPROVE), release(), self.sign)
        got = authority.verify(value, REPOSITORY)
        self.assertEqual((got["kind"], got["commit"], got["artifact_sha256"], got["rules"], got["uses"]),
                         ("approval", "a" * 40, "b" * 64, [], 1))

    def test_only_a_component_is_named_in_the_signed_document(self):
        """Releases pinned to older tooling reject a document with an extra field."""
        single = approve.decide(Ui(approve.APPROVE), release(), self.sign)
        self.assertNotIn("application", authority.verify(single, REPOSITORY))
        named = approve.decide(Ui(approve.APPROVE), release(component=True), self.sign)
        self.assertEqual(authority.verify(named, REPOSITORY)["application"], "saksham")

    def test_waiting_release_says_whether_it_is_a_component(self):
        found = approve.waiting(Records(), REPOSITORY, "saksham")
        self.assertIs(found["component"], False)

    def test_destructive_changes_are_shown_and_covered(self):
        ui = Ui(approve.APPROVE)
        value = approve.decide(ui, release(migrations=[
            {"name": "030_drop", "sha256": "c", "risk": ["DROP TABLE t"]}]), self.sign)
        self.assertIn("DESTRUCTIVE", ui.shown)
        self.assertIn("DROP TABLE t", ui.shown)
        self.assertEqual(authority.verify(value, REPOSITORY)["rules"], ["destructive-migrations"])

    def test_cancel_or_closing_signs_nothing(self):
        for button in (approve.CANCEL, None):
            self.assertIsNone(approve.decide(Ui(button), release(), self.sign))
        self.assertEqual(self.signed, [])

    def test_a_release_that_is_not_ready_cannot_be_approved_normally(self):
        ui = Ui(approve.APPROVE)
        self.assertIsNone(approve.decide(ui, release(problems=["checks running"]), self.sign))
        self.assertNotIn(approve.APPROVE, ui.buttons)
        self.assertEqual(self.signed, [])

    def test_exception_is_scoped_to_what_was_picked(self):
        ui = Ui(approve.EXCEPTION, picked=[authority.RULES["required-checks"]])
        value = approve.decide(ui, release(problems=["checks failing"]), self.sign)
        got = authority.verify(value, REPOSITORY)
        self.assertEqual((got["kind"], got["rules"], got["reason"]), ("override", ["required-checks"], "urgent fix"))
        for ui in (Ui(approve.EXCEPTION, picked=None),
                   Ui(approve.EXCEPTION, picked=[authority.RULES["staging"]], reason="  ")):
            self.assertIsNone(approve.decide(ui, release(), self.sign))

    def test_installed_copy_is_complete_and_protected(self):
        command = approve.install_command(base.ROOT)
        self.assertIn("policy/executive-override-signers", approve.FILES)
        for name in approve.FILES:
            self.assertTrue((base.ROOT / name).is_file(), name)
            self.assertIn(f".incoming/Approval/{name}", command)
        self.assertIn("chown -R root:wheel", command)
        self.assertIn("/usr/bin/python3 -I", command)
        self.assertNotIn("--demo", command)

    def test_a_key_file_without_passphrase_or_hardware_is_refused(self):
        document = authority.approval_document(REPOSITORY, "a" * 40, "b" * 64, False)
        with self.assertRaisesRegex(authority.Invalid, "no passphrase"):
            authority.sign_document(document, self.owner)


if __name__ == "__main__":
    unittest.main()
