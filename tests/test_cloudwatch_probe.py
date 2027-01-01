import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/fieldzilla-production"))
import api_only_acceptance as acc  # noqa: E402
import api_only_runner as runner  # noqa: E402
from api_only_rollout import UnsafeRollout  # noqa: E402


class FakeAws:
    def __init__(self, http=None, errors=None, cpu=None, healthy=1, fail=None):
        self.http = {"e5": "0", "p95": "250"} if http is None else http
        self.errors = {"n": "0"} if errors is None else errors
        self.cpu = [{"Maximum": 7.5}, {"Maximum": 11.0}] if cpu is None else cpu
        self.healthy, self.fail, self.calls = healthy, fail, []

    def __call__(self, service, action, request):
        self.calls.append((service, action))
        if self.fail == service:
            raise UnsafeRollout("denied")
        if (service, action) == ("logs", "start-query"):
            return {"queryId": "http" if "http.request" in request["queryString"] else "err"}
        if (service, action) == ("logs", "get-query-results"):
            row = self.http if request["queryId"] == "http" else self.errors
            return {"status": "Complete", "results": [[{"field": k, "value": v} for k, v in row.items()]] if row else []}
        if service == "cloudwatch":
            return {"Datapoints": self.cpu}
        if service == "elbv2":
            return {"TargetHealthDescriptions": [{"TargetHealth": {"State": "healthy"}}] * self.healthy
                    + [{"TargetHealth": {"State": "draining"}}]}
        raise AssertionError((service, action))


def probe(aws):
    return acc.CloudWatchProbe(aws, target_group="tg", started_at=1000, now=lambda: 1200, sleep=lambda n: None)


class ProbeTests(unittest.TestCase):
    def test_measures_the_five_values(self):
        self.assertEqual(probe(FakeAws())(), {"http_5xx": 0.0, "error_log_lines": 0.0, "healthy_targets": 1,
                                              "p95_seconds": 0.25, "db_cpu_percent": 11.0})

    def test_window_never_reaches_before_the_deploy(self):
        aws = FakeAws()
        seen = []
        orig = aws.__call__
        aws.__class__.__call__ = lambda self, s, a, r: (seen.append(r.get("startTime")) or orig(s, a, r))
        probe(aws)()
        aws.__class__.__call__ = orig.__func__ if hasattr(orig, "__func__") else aws.__class__.__call__
        self.assertTrue(all(v >= 1000 for v in seen if v))

    def test_missing_values_become_breaches_not_passes(self):
        sample = probe(FakeAws(http={}, cpu=[]))()
        self.assertIsNone(sample["p95_seconds"])
        self.assertIsNone(sample["db_cpu_percent"])
        thresholds = {"max_5xx": 0, "max_error_log_lines": 0, "min_healthy_targets": 1,
                      "max_p95_seconds": 5.0, "max_db_cpu_percent": 60.0}
        self.assertGreaterEqual(len(acc.evaluate(sample, thresholds)), 2)

    def test_an_aws_failure_raises(self):
        with self.assertRaises(UnsafeRollout):
            probe(FakeAws(fail="cloudwatch"))()

    def test_adapter_allow_list_is_read_only_for_these_services(self):
        self.assertEqual(runner.ApiAws.ALLOWED["logs"], {"start-query", "get-query-results", "get-log-events"})   # v26: get-log-events reads the migration task log (IAM-DESIGN-F5), nothing else widened
        self.assertEqual(runner.ApiAws.ALLOWED["cloudwatch"], {"get-metric-statistics"})


if __name__ == "__main__":
    unittest.main()
