"""Measured acceptance for an API-only rollout, with automatic recovery on breach.

The owner's single rollout approval binds the manifest bytes, including the `acceptance` section
(window and thresholds) and the only permitted recovery target (the manifest's prior API task
definition). A breach restores that target and nothing else, once, within the same run.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from api_only_rollout import UnsafeRollout

MIN_WINDOW, MAX_WINDOW = 600, 3600
THRESHOLDS = {
    "max_5xx": (int, 0, 1000),
    "max_error_log_lines": (int, 0, 10000),
    "min_healthy_targets": (int, 1, 10),
    "max_p95_seconds": (float, 0.1, 60.0),
    "max_db_cpu_percent": (float, 1.0, 100.0),
}
Probe = Callable[[], dict[str, Any]]


def validate_acceptance(section: Any) -> dict[str, Any]:
    if not isinstance(section, dict) or set(section) != {"window_seconds", "interval_seconds", "thresholds"}:
        raise UnsafeRollout("Acceptance section fields differ")
    window, interval = section["window_seconds"], section["interval_seconds"]
    if not (isinstance(window, int) and not isinstance(window, bool) and MIN_WINDOW <= window <= MAX_WINDOW):
        raise UnsafeRollout("Acceptance window is outside 10 to 60 minutes")
    if not (isinstance(interval, int) and not isinstance(interval, bool) and 15 <= interval <= 300 and interval <= window // 2):
        raise UnsafeRollout("Acceptance interval is outside bounds")
    thresholds = section["thresholds"]
    if not isinstance(thresholds, dict) or set(thresholds) != set(THRESHOLDS):
        raise UnsafeRollout("Acceptance thresholds must name every measure")
    for name, (kind, low, high) in THRESHOLDS.items():
        value = thresholds[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (kind is int and not isinstance(value, int)):
            raise UnsafeRollout(f"Acceptance threshold {name} has the wrong type")
        if not low <= value <= high:
            raise UnsafeRollout(f"Acceptance threshold {name} is outside bounds")
    return section


def evaluate(sample: dict[str, Any], thresholds: dict[str, Any]) -> list[str]:
    """Return breaches. A missing or malformed measurement is itself a breach (fail closed)."""
    breaches = []
    checks = (
        ("http_5xx", "max_5xx", lambda v, t: v <= t),
        ("error_log_lines", "max_error_log_lines", lambda v, t: v <= t),
        ("healthy_targets", "min_healthy_targets", lambda v, t: v >= t),
        ("p95_seconds", "max_p95_seconds", lambda v, t: v <= t),
        ("db_cpu_percent", "max_db_cpu_percent", lambda v, t: v <= t),
    )
    for measure, limit, ok in checks:
        value = sample.get(measure)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            breaches.append(f"{measure}: not measured")
        elif not ok(value, thresholds[limit]):
            breaches.append(f"{measure}={value} breaches {limit}={thresholds[limit]}")
    return breaches


ROLLOUT_ALLOWANCE = 1200   # two bounded 10-minute convergence polls cannot exceed this with API calls
RECOVERY_ALLOWANCE = 900   # one bounded 10-minute convergence poll plus API calls
MEASUREMENT_SLACK = 300    # probe latency across the window


def required_seconds(acceptance) -> int:
    return ROLLOUT_ALLOWANCE + acceptance["window_seconds"] + MEASUREMENT_SLACK + RECOVERY_ALLOWANCE


def assert_time_budget(acceptance, *, now: float, receipt_expires_at: float, workflow_deadline: float,
                       credentials_expire_at: float) -> None:
    """Before any mutation: receipt, workflow and STS session must outlast rollout + window + worst-case recovery."""
    need = now + required_seconds(acceptance)
    for name, limit in (("owner receipt validity", receipt_expires_at), ("workflow time limit", workflow_deadline),
                        ("STS session", credentials_expire_at)):
        if not isinstance(limit, (int, float)) or isinstance(limit, bool) or limit != limit or limit < need:
            raise UnsafeRollout(f"Insufficient {name} for rollout, measurement and authorised recovery; nothing was changed")


def assert_complete_baseline(sample, thresholds) -> None:
    """A real, complete, fresh pre-cutover measurement within thresholds is required to deploy at all."""
    if not isinstance(sample, dict):
        raise UnsafeRollout("Pre-cutover baseline returned no measurements")
    problems = evaluate(sample, thresholds)
    if problems:
        raise UnsafeRollout("Pre-cutover baseline is incomplete or already outside thresholds: " + "; ".join(problems))


def run_acceptance(acceptance, probe: Probe, *, sleep=time.sleep, clock=time.monotonic) -> dict[str, Any]:
    start, samples = clock(), []
    while True:
        try:
            sample = probe()
            if not isinstance(sample, dict):
                raise UnsafeRollout("Probe returned malformed measurements")
        except Exception as error:  # noqa: BLE001 - after cutover every probe failure must trigger recovery
            breaches = [f"measurement failed: {type(error).__name__}: {str(error)[:120]}"]
            samples.append({"elapsed": round(clock() - start), "breaches": breaches})
            return {"accepted": False, "breaches": breaches, "samples": samples}
        breaches = evaluate(sample, acceptance["thresholds"])
        if clock() - start > acceptance["window_seconds"] + MEASUREMENT_SLACK:
            breaches.append("measurement overran its time budget")
        samples.append({"elapsed": round(clock() - start), "breaches": breaches})
        if breaches:
            return {"accepted": False, "breaches": breaches, "samples": samples}
        if clock() - start >= acceptance["window_seconds"]:
            return {"accepted": True, "breaches": [], "samples": samples}
        sleep(acceptance["interval_seconds"])


LOG_GROUP = "/synergie/fieldzilla/production/api"
DB_INSTANCE = "fieldzilla-production"
SAMPLE_SECONDS = 300


class CloudWatchProbe:
    """Read-only production measurements through the bounded AWS adapter. Any failure raises (fail closed)."""

    def __init__(self, aws, *, target_group, started_at, now=time.time, sleep=time.sleep):
        self.aws, self.target_group, self.started_at = aws, target_group, int(started_at)
        self.now, self.sleep = now, sleep

    def _insights(self, query, start, end):
        started = self.aws("logs", "start-query", {
            "logGroupName": LOG_GROUP, "startTime": start, "endTime": end, "queryString": query})
        query_id = started.get("queryId")
        if not isinstance(query_id, str):
            raise UnsafeRollout("Log query did not start")
        for _ in range(40):
            result = self.aws("logs", "get-query-results", {"queryId": query_id})
            if result.get("status") == "Complete":
                rows = result.get("results", [])
                return {f["field"]: f["value"] for f in rows[0]} if rows else {}
            if result.get("status") in {"Failed", "Cancelled", "Timeout"}:
                break
            self.sleep(3)
        raise UnsafeRollout("Log query did not complete")

    @staticmethod
    def _number(row, key):
        try:
            return float(row[key])
        except (KeyError, TypeError, ValueError):
            return None

    def baseline(self):
        """Fresh pre-cutover sample over the preceding window, independent of when this probe was created."""
        end = int(self.now())
        return self._sample(end - SAMPLE_SECONDS, end)

    def __call__(self):
        end = int(self.now())
        return self._sample(max(self.started_at, end - SAMPLE_SECONDS), end)

    def _sample(self, start, end):
        http = self._insights(
            'filter event="http.request" | stats sum(status >= 500) as e5, pct(duration_ms, 95) as p95',
            start, end)
        errors = self._insights('filter level="ERROR" | stats count(*) as n', start, end)
        cpu = self.aws("cloudwatch", "get-metric-statistics", {
            "Namespace": "AWS/RDS", "MetricName": "CPUUtilization",
            "Dimensions": [{"Name": "DBInstanceIdentifier", "Value": DB_INSTANCE}],
            "StartTime": start, "EndTime": end, "Period": 60, "Statistics": ["Maximum"]})
        points = [p.get("Maximum") for p in cpu.get("Datapoints", []) if isinstance(p.get("Maximum"), (int, float))]
        health = self.aws("elbv2", "describe-target-health", {"TargetGroupArn": self.target_group})
        healthy = sum(1 for t in health.get("TargetHealthDescriptions", [])
                      if t.get("TargetHealth", {}).get("State") == "healthy")
        p95 = self._number(http, "p95")
        return {
            "http_5xx": self._number(http, "e5"),
            "error_log_lines": self._number(errors, "n") if errors else 0,
            "healthy_targets": healthy,
            "p95_seconds": None if p95 is None else p95 / 1000.0,
            "db_cpu_percent": max(points) if points else None,
        }
