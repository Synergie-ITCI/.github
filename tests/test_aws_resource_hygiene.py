import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import aws_resource_hygiene as hygiene  # noqa: E402

TODAY = dt.date(2026, 1, 20)


def resource(kind="ec2-instance", state="running", restart_at="", **tags):
    return hygiene.Resource(kind, "r-1", "r", {k.lower(): v for k, v in tags.items()}, state, restart_at)


class ReadOnlyTests(unittest.TestCase):
    def test_refuses_every_non_read_verb_without_running_it(self):
        calls = []
        aws = hygiene.Aws(runner=lambda *a, **k: calls.append(a))
        for verb in ("delete-db-instance", "stop-instances", "create-tags", "put-object", "get-secret-value"):
            with self.assertRaises(ValueError):
                aws.call("svc", verb)
        self.assertEqual([], calls)

    def test_policy_grants_reads_only(self):
        policy = json.loads((ROOT / "iam/aws-resource-hygiene-policy.template.json").read_text())
        for statement in policy["Statement"]:
            self.assertEqual("Allow", statement["Effect"])
            for action in statement["Action"]:
                name = action.split(":", 1)[1]
                self.assertRegex(name, r"^(Describe|List|Get|View)", action)
                self.assertNotIn("*", action)
                self.assertNotIn(name, ("GetSecretValue", "GetObject", "GetParameter"))


class ClassifyTests(unittest.TestCase):
    def test_expired_temporary_resource_is_overdue(self):
        found = hygiene.classify([resource(Owner="a", Purpose="p", DeleteAfter="2026-01-19")], TODAY)
        self.assertEqual(1, len(found["overdue"]))
        self.assertEqual([], found["temporary_incomplete"])

    def test_expiry_today_is_due_not_overdue(self):
        found = hygiene.classify([resource(Owner="a", Purpose="p", ExpiryDate="2026-01-20")], TODAY)
        self.assertEqual((0, 1), (len(found["overdue"]), len(found["due"])))

    def test_retention_tag_is_never_proposed_for_removal(self):
        found = hygiene.classify([resource(DeleteAfter="2025-01-01", RetainUntil="2027-01-01")], TODAY)
        self.assertEqual([], found["overdue"])
        self.assertEqual(1, len(found["protected"]))

    def test_unreadable_date_is_reported_not_passed(self):
        found = hygiene.classify([resource(Owner="a", Purpose="p", DeleteAfter="next week")], TODAY)
        self.assertIn("unreadable", found["temporary_incomplete"][0][1])
        self.assertEqual([], found["overdue"])

    def test_temporary_without_owner_or_date(self):
        found = hygiene.classify([resource(Lifecycle="temporary")], TODAY)
        self.assertEqual("owner, purpose, expiry date", found["temporary_incomplete"][0][1])

    def test_stopped_database_is_flagged(self):
        found = hygiene.classify([resource("rds-instance", "stopped", "2026-01-25", Owner="a")], TODAY)
        self.assertEqual("2026-01-25", found["stopped_databases"][0][1])


class FakeAws:
    """Every listing is empty except one expired database; EC2 can be made to fail."""

    def __init__(self, fail=None, expired=True):
        self.fail, self.expired = fail, expired

    def call(self, service, verb, *args, region=None):
        if (service, verb) == self.fail:
            raise hygiene.AwsError("access denied")
        if (service, verb) == ("rds", "describe-db-instances") and self.expired:
            return {"DBInstances": [{"DBInstanceIdentifier": "tmp", "DBInstanceStatus": "available",
                                     "TagList": [{"Key": "DeleteAfter", "Value": "2026-01-01"}]}]}
        empty = {"describe-instances": "Reservations", "describe-volumes": "Volumes",
                 "describe-snapshots": "Snapshots", "describe-db-instances": "DBInstances",
                 "describe-db-snapshots": "DBSnapshots", "get-instances": "instances", "get-disks": "disks",
                 "get-instance-snapshots": "instanceSnapshots", "list-secrets": "SecretList",
                 "get-cost-and-usage": "ResultsByTime"}
        return {empty[verb]: []}


class MainTests(unittest.TestCase):
    def run_check(self, aws):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.md"
            status = hygiene.main(["--region", "r", "--output", str(output)], aws=aws, today=TODAY)
            return status, output.read_text()

    def test_overdue_fails_the_run_and_proposes_no_execution(self):
        status, report = self.run_check(FakeAws())
        self.assertEqual(1, status)
        self.assertIn("`tmp`", report)
        self.assertIn("not executed", report)

    def test_clean_account_passes(self):
        self.assertEqual(0, self.run_check(FakeAws(expired=False))[0])

    def test_unreadable_service_is_incomplete_not_clean(self):
        status, report = self.run_check(FakeAws(fail=("ec2", "describe-instances"), expired=False))
        self.assertEqual(2, status)
        self.assertIn("Not checked", report)

    def test_cost_spike_needs_both_ratio_and_size(self):
        days = [{"TimePeriod": {"Start": (TODAY - dt.timedelta(days=n)).isoformat()},
                 "Groups": [{"Keys": ["S"], "Metrics": {"UnblendedCost": {"Amount": "5" if n <= 7 else "1"}}}]}
                for n in range(1, 15)]
        aws = SimpleNamespace(call=lambda *a, **k: {"ResultsByTime": days})
        self.assertIn("S", hygiene.cost_summary(aws, TODAY)["spikes"])


class WorkflowTests(unittest.TestCase):
    def test_workflow_refuses_public_callers(self):
        text = (ROOT / ".github/workflows/aws-resource-hygiene.yml").read_text()
        self.assertIn("github.event.repository.private", text)
        self.assertNotIn("secrets:", text)


if __name__ == "__main__":
    unittest.main()
