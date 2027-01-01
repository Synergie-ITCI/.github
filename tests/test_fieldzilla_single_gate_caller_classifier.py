"""The deployment-risk exception accepts only the three reviewed FieldZilla single-Gate-D callers, byte for byte."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "pr-qa" / "pr_qa.py"
spec = importlib.util.spec_from_file_location("single_gate_pr_qa_engine", ENGINE)
engine = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(ENGINE.parent))
sys.modules[spec.name] = engine
spec.loader.exec_module(engine)

REPO = "Synergie-ITCI/programme-management-platform"
PATHS = list(engine.FIELDZILLA_SINGLE_GATE_CALLERS)


def ctx(repo=REPO):
    return SimpleNamespace(event={"repository": {"full_name": repo}})


def text(path):
    return (ROOT / engine.FIELDZILLA_SINGLE_GATE_CALLERS[path]).read_text()


class SingleGateCallerClassifierTests(unittest.TestCase):
    def test_exact_templates_are_recognised(self):
        for path in PATHS:
            with self.subTest(path=path):
                self.assertTrue(engine.fieldzilla_single_gate_caller_details(ctx(), path, text(path)))

    def test_any_byte_difference_is_refused(self):
        for path in PATHS:
            with self.subTest(path=path):
                self.assertFalse(engine.fieldzilla_single_gate_caller_details(ctx(), path, text(path) + "\n# x\n"))
                for tampered in (
                    text(path).replace("@fieldzilla-exec-v1\n", "@fieldzilla-exec-v1\n", 1) + "# fieldzilla-exec-v9\n",
                    text(path).replace("@fieldzilla-exec-v1", "@fieldzilla-exec-vX"),
                    text(path).replace("fieldzilla-exec-v1", "fieldzilla-exec-v0"),
                    text(path).replace("fieldzilla-exec-v1", "fieldzilla-exec-v01"),
                    text(path).replace("workflow-tag: fieldzilla-exec-v1", "workflow-tag: fieldzilla-exec-v2", 1),
                ):
                    if tampered != text(path):
                        self.assertFalse(engine.fieldzilla_single_gate_caller_details(ctx(), path, tampered), tampered[:80])
                self.assertFalse(engine.fieldzilla_single_gate_caller_details(
                    ctx(), path, text(path).replace("refs/heads/main", "refs/heads/dev")))

    def test_a_future_executor_version_is_accepted_only_when_used_consistently(self):
        for path in PATHS:
            for version in ("2", "3", "12"):
                body = text(path)
                one = body.replace("fieldzilla-exec-v1", "fieldzilla-exec-v" + version).replace(
                    "fieldzilla-exec-v2", "fieldzilla-exec-v" + version).replace("fieldzilla-exec-v3", "fieldzilla-exec-v" + version)
                self.assertTrue(engine.fieldzilla_single_gate_caller_details(ctx(), path, one), (path, version))
                if body.count("fieldzilla-exec-v") > 1:
                    mixed = one.replace("fieldzilla-exec-v" + version, "fieldzilla-exec-v99", 1)
                    self.assertFalse(engine.fieldzilla_single_gate_caller_details(ctx(), path, mixed), (path, version))

    def test_the_publish_caller_never_admits_v1_but_the_legacy_gate_d_callers_keep_it(self):
        publish = ".github/workflows/fieldzilla-production-publish-accepted.yml"
        body = text(publish)
        self.assertTrue(engine.fieldzilla_single_gate_caller_details(ctx(), publish, body))
        consistent_v1 = body.replace("fieldzilla-exec-v2", "fieldzilla-exec-v1")
        self.assertNotEqual(consistent_v1, body)
        self.assertFalse(engine.fieldzilla_single_gate_caller_details(ctx(), publish, consistent_v1))
        self.assertTrue(engine.fieldzilla_single_gate_caller_details(
            ctx(), publish, body.replace("fieldzilla-exec-v2", "fieldzilla-exec-v7")))
        for legacy in PATHS:
            if legacy != publish:
                self.assertTrue(engine.fieldzilla_single_gate_caller_details(ctx(), legacy, text(legacy)))  # v1, exact

    def test_other_repository_or_path_is_refused(self):
        path = PATHS[0]
        self.assertFalse(engine.fieldzilla_single_gate_caller_details(ctx("Synergie-ITCI/other"), path, text(path)))
        self.assertFalse(engine.fieldzilla_single_gate_caller_details(ctx(), ".github/workflows/other.yml", text(path)))
        self.assertFalse(engine.fieldzilla_single_gate_caller_details(ctx(), PATHS[1], text(PATHS[0])))

    def test_templates_have_no_steps_secrets_or_aws_authority(self):
        for path in PATHS:
            body = text(path)
            self.assertNotIn("steps:", body)
            self.assertNotIn("secrets", body)
            self.assertNotIn("role-to-assume", body)
            import re
            self.assertEqual(len(re.findall(r"@fieldzilla-exec-v[1-9][0-9]*\n", body)), body.count("uses:"))
            # GitHub rejects the fully qualified form in `uses` ("reference to workflow should be either a valid
            # branch, tag, or commit", seen on the first dispatch); the OIDC claim still reads refs/tags/<tag>.
            self.assertNotIn("@refs/", body)


if __name__ == "__main__":
    unittest.main()
