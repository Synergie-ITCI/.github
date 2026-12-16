"""Only the exact reviewed synthetic staging probe may pass deployment-risk QA."""

import hashlib
import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "pr-qa" / "pr_qa.py"
SPEC = importlib.util.spec_from_file_location("fieldzilla_p0_probe_pr_qa", ENGINE)
engine = importlib.util.module_from_spec(SPEC)
sys.path.insert(0, str(ENGINE.parent))
sys.modules[SPEC.name] = engine
SPEC.loader.exec_module(engine)
FIXTURES = ROOT / "tests" / "fixtures" / "fieldzilla-p0-staging-probe"
WORKFLOW = engine.FIELDZILLA_P0_PROBE_WORKFLOW_PATH
SCRIPT = engine.FIELDZILLA_P0_PROBE_SCRIPT_PATH


class FieldZillaP0ProbeClassifierTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / WORKFLOW).parent.mkdir(parents=True)
        (self.root / SCRIPT).parent.mkdir(parents=True)
        shutil.copyfile(FIXTURES / "workflow.yml", self.root / WORKFLOW)
        shutil.copyfile(FIXTURES / "script.py", self.root / SCRIPT)
        self.ctx = SimpleNamespace(
            repo=self.root,
            config={},
            event={"repository": {"full_name": "Synergie-ITCI/programme-management-platform"}},
        )

    def test_exact_reviewed_probe_only(self):
        text = (self.root / WORKFLOW).read_text(encoding="utf-8")
        self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), engine.FIELDZILLA_P0_PROBE_WORKFLOW_SHA256)
        self.assertEqual(hashlib.sha256((self.root / SCRIPT).read_bytes()).hexdigest(), engine.FIELDZILLA_P0_PROBE_SCRIPT_SHA256)
        self.assertTrue(engine.fieldzilla_p0_staging_probe_details(self.ctx, WORKFLOW, text))
        details, paths = engine.classify_safe_deployment_workflows(self.ctx, [WORKFLOW])
        self.assertEqual(paths, {WORKFLOW})
        self.assertIn("FIELDZILLA_P0_STAGING_PROBE", details[0])

    def test_workflow_or_script_change_restores_gate_d_failure(self):
        workflow = self.root / WORKFLOW
        original = workflow.read_text(encoding="utf-8")
        for changed in (
            original.replace("refs/heads/main", "refs/heads/development"),
            original.replace("persist-credentials: false", "persist-credentials: true"),
            original + "\n# unreviewed\n",
        ):
            with self.subTest(changed=changed[-35:]):
                workflow.write_text(changed, encoding="utf-8")
                self.assertEqual(engine.classify_safe_deployment_workflows(self.ctx, [WORKFLOW]), ([], set()))
                if "refs/heads/main" in changed:
                    self.assertIn("controlled Gate D safe shape", engine.unsafe_deployment_workflow_details(self.ctx, [WORKFLOW])[0])
        workflow.write_text(original, encoding="utf-8")
        (self.root / SCRIPT).write_bytes((self.root / SCRIPT).read_bytes() + b"\n# unreviewed\n")
        self.assertFalse(engine.fieldzilla_p0_staging_probe_details(self.ctx, WORKFLOW, original))

    def test_wrong_repository_or_path_is_rejected(self):
        text = (self.root / WORKFLOW).read_text(encoding="utf-8")
        self.ctx.event["repository"]["full_name"] = "Synergie-ITCI/other"
        self.assertFalse(engine.fieldzilla_p0_staging_probe_details(self.ctx, WORKFLOW, text))
        self.ctx.event["repository"]["full_name"] = "Synergie-ITCI/programme-management-platform"
        self.assertFalse(engine.fieldzilla_p0_staging_probe_details(self.ctx, "other.yml", text))


if __name__ == "__main__":
    unittest.main()
