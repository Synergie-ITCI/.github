"""IAM review preparation is automated; widening is flagged; nothing is applied."""

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/fieldzilla-production"))
sys.path.insert(0, str(ROOT / "tests"))
from iam_review import prepare, widening  # noqa: E402
from test_production_application_iam import PolicyTests  # noqa: E402

INSTANCE = "arn:aws:ecs:ap-south-1:918870682888:container-instance/fieldzilla-production/" + "d" * 32


def inputs():
    case = PolicyTests("test_no_unbounded_resource_secret_read_or_routing_write")
    case.setUp()
    return case.inputs


class IamReview(unittest.TestCase):
    def test_package_is_rendered_hashed_and_never_applied(self):
        package = prepare(inputs())
        self.assertFalse(package["applied"])
        self.assertEqual(len(package["policy_sha256"]), 64)
        self.assertEqual(package["widening"], None)

    def test_identical_policy_has_no_changes_and_no_widening(self):
        base = prepare(inputs())["policy"]
        package = prepare(inputs(), current=base)
        self.assertEqual(package["changed_statements"], [])
        self.assertEqual(package["widening"], [])

    def test_new_release_values_change_statements_without_widening(self):
        base = prepare(inputs())["policy"]
        nxt = inputs()
        nxt["snapshot_id"] = "fieldzilla-production-pre-release-20261222"
        package = prepare(nxt, current=base)
        self.assertTrue(package["changed_statements"])
        self.assertEqual(package["widening"], [])

    def test_widening_is_flagged(self):
        base = prepare(inputs())["policy"]
        wide = copy.deepcopy(base)
        wide["Statement"][0]["Action"] = wide["Statement"][0]["Action"] + ["ecs:*"]
        wide["Statement"][1]["Resource"] = ["*"]
        wide["Statement"].append({"Sid": "New", "Effect": "Allow", "Action": ["s3:GetObject"], "Resource": ["arn:x"]})
        found = widening(base, wide)
        self.assertTrue(any("wildcard Action" in f for f in found))
        self.assertTrue(any("Resource '*'" in f for f in found))
        self.assertTrue(any("new statement" in f for f in found))


if __name__ == "__main__":
    unittest.main()
