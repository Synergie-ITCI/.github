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


def run_acceptance(acceptance, probe: Probe, *, sleep=time.sleep, clock=time.monotonic) -> dict[str, Any]:
    start, samples = clock(), []
    while True:
        sample = probe()
        breaches = evaluate(sample, acceptance["thresholds"])
        samples.append({"elapsed": round(clock() - start), "breaches": breaches})
        if breaches:
            return {"accepted": False, "breaches": breaches, "samples": samples}
        if clock() - start >= acceptance["window_seconds"]:
            return {"accepted": True, "breaches": [], "samples": samples}
        sleep(acceptance["interval_seconds"])
