#!/usr/bin/env python3
"""Read-only AWS resource expiry, ownership and cost check.

Report only. It never creates, changes, stops or deletes anything: every AWS
call goes through `Aws.call`, which refuses any verb that is not a describe,
list or get. Cleanup is written as a recommendation for an owner to approve.

Exit status: 0 nothing overdue, 1 overdue or stopped databases need attention,
2 the check could not see enough to be trusted.

Tags understood (matched without regard to case):
  Owner, Purpose, Project (or Application), Environment,
  Lifecycle=temporary, ExpiryDate (or ExpiresAt, DeleteAfter) as YYYY-MM-DD.
RetainUntil protects a resource: it is reported for review, never for removal.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from dataclasses import dataclass, field

READ_PREFIXES = ("describe-", "list-", "get-")
# Reads that return secret values or contents are not needed here.
BLOCKED = {"get-secret-value", "batch-get-secret-value", "get-parameter", "get-parameters",
           "get-parameters-by-path", "get-object"}
EXPIRY_KEYS = ("expirydate", "expiresat", "deleteafter")
WARN_DAYS = 7
SPIKE_RATIO = 1.2
SPIKE_MINIMUM_USD = 10.0


class AwsError(RuntimeError):
    pass


class Aws:
    def __init__(self, runner=subprocess.run):
        self._run = runner

    def call(self, service, verb, *args, region=None):
        if verb in BLOCKED or not verb.startswith(READ_PREFIXES):
            raise ValueError(f"refusing non-read call: {service} {verb}")
        command = ["aws", service, verb, "--output", "json", *args]
        if region:
            command += ["--region", region]
        result = self._run(command, capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise AwsError(f"{service} {verb}: {' '.join(result.stderr.split())[:200]}")
        return json.loads(result.stdout or "{}")


@dataclass
class Resource:
    kind: str
    identifier: str
    region: str
    tags: dict = field(default_factory=dict)
    state: str = ""
    restart_at: str = ""


def lower_tags(items, key="Key", value="Value"):
    return {str(t.get(key, "")).lower(): str(t.get(value, "")) for t in items or []}


def collect(aws, region):
    """Return (resources, errors). One unreadable service never hides the others."""
    found, errors = [], []

    def section(name, function):
        try:
            found.extend(function())
        except (AwsError, KeyError, ValueError) as error:
            errors.append(f"{name} ({region}): {error}")

    def instances():
        data = aws.call("ec2", "describe-instances", region=region)
        return [Resource("ec2-instance", i["InstanceId"], region, lower_tags(i.get("Tags")), i["State"]["Name"])
                for r in data["Reservations"] for i in r["Instances"] if i["State"]["Name"] != "terminated"]

    def volumes():
        data = aws.call("ec2", "describe-volumes", region=region)
        return [Resource("ebs-volume", v["VolumeId"], region, lower_tags(v.get("Tags")), v["State"])
                for v in data["Volumes"]]

    def snapshots():
        data = aws.call("ec2", "describe-snapshots", "--owner-ids", "self", region=region)
        return [Resource("ebs-snapshot", s["SnapshotId"], region, lower_tags(s.get("Tags")))
                for s in data["Snapshots"]]

    def databases():
        data = aws.call("rds", "describe-db-instances", region=region)
        return [Resource("rds-instance", d["DBInstanceIdentifier"], region, lower_tags(d.get("TagList")),
                         d["DBInstanceStatus"], str(d.get("AutomaticRestartTime", "")))
                for d in data["DBInstances"]]

    def database_snapshots():
        data = aws.call("rds", "describe-db-snapshots", "--snapshot-type", "manual", region=region)
        return [Resource("rds-snapshot", s["DBSnapshotIdentifier"], region, lower_tags(s.get("TagList")))
                for s in data["DBSnapshots"]]

    def lightsail(verb, key, kind):
        def run():
            data = aws.call("lightsail", verb, region=region)
            return [Resource(kind, x["name"], region, lower_tags(x.get("tags"), "key", "value"),
                             str((x.get("state") or {}).get("name", "")) if isinstance(x.get("state"), dict)
                             else str(x.get("state", "")))
                    for x in data[key] if not x.get("isFromAutoSnapshot")]
        return run

    def secrets():
        data = aws.call("secretsmanager", "list-secrets", region=region)
        return [Resource("secret", s["Name"], region, lower_tags(s.get("Tags")))
                for s in data["SecretList"] if not s.get("OwningService")]

    for name, function in (
        ("EC2 instances", instances), ("EBS volumes", volumes), ("EBS snapshots", snapshots),
        ("RDS instances", databases), ("RDS snapshots", database_snapshots),
        ("Lightsail instances", lightsail("get-instances", "instances", "lightsail-instance")),
        ("Lightsail disks", lightsail("get-disks", "disks", "lightsail-disk")),
        ("Lightsail snapshots", lightsail("get-instance-snapshots", "instanceSnapshots", "lightsail-snapshot")),
        ("Secrets", secrets),
    ):
        section(name, function)
    return found, errors


def expiry_of(resource):
    """Return (date or None, problem or None). An unreadable date is a problem, not a pass."""
    for key in EXPIRY_KEYS:
        value = resource.tags.get(key)
        if value:
            try:
                return dt.date.fromisoformat(value.strip()[:10]), None
            except ValueError:
                return None, f"unreadable {key} value"
    return None, None


def classify(resources, today):
    findings = {"overdue": [], "due": [], "stopped_databases": [], "temporary_incomplete": [],
                "unowned": [], "protected": []}
    for resource in resources:
        tags = resource.tags
        expires, problem = expiry_of(resource)
        temporary = tags.get("lifecycle", "").lower() == "temporary" or any(tags.get(k) for k in EXPIRY_KEYS)
        if resource.kind == "rds-instance" and resource.state == "stopped":
            findings["stopped_databases"].append((resource, resource.restart_at or "within 7 days of stopping"))
        if temporary:
            missing = [k for k in ("owner", "purpose") if not tags.get(k)]
            if expires is None:
                missing.append(problem or "expiry date")
            if missing:
                findings["temporary_incomplete"].append((resource, ", ".join(missing)))
        elif not tags.get("owner"):
            findings["unowned"].append((resource, ""))
        if expires is None:
            continue
        if tags.get("retainuntil"):
            findings["protected"].append((resource, f"retain until {tags['retainuntil']}"))
        elif expires < today:
            findings["overdue"].append((resource, f"expired {expires.isoformat()}"))
        elif (expires - today).days <= WARN_DAYS:
            findings["due"].append((resource, f"expires {expires.isoformat()}"))
    return findings


def cost_summary(aws, today):
    """Compare the last seven complete days with the seven before, by service and project."""
    start = today - dt.timedelta(days=14)
    middle = today - dt.timedelta(days=7)

    def query(group):
        data = aws.call("ce", "get-cost-and-usage",
                        "--time-period", f"Start={start},End={today}",
                        "--granularity", "DAILY", "--metrics", "UnblendedCost",
                        "--group-by", group, region="us-east-1")
        totals = {}
        for day in data["ResultsByTime"]:
            recent = dt.date.fromisoformat(day["TimePeriod"]["Start"]) >= middle
            for row in day["Groups"]:
                pair = totals.setdefault(row["Keys"][0], [0.0, 0.0])
                pair[1 if recent else 0] += float(row["Metrics"]["UnblendedCost"]["Amount"])
        return totals

    services = query("Type=DIMENSION,Key=SERVICE")
    services.pop("Tax", None)
    spikes = {name: pair for name, pair in services.items()
              if pair[1] - pair[0] >= SPIKE_MINIMUM_USD and pair[1] >= pair[0] * SPIKE_RATIO}
    return {"services": services, "projects": query("Type=TAG,Key=Application"), "spikes": spikes}


def render(findings, costs, errors, today):
    lines = [f"# AWS resource hygiene, {today.isoformat()}", "",
             "Report only. Nothing was changed. Every removal needs the owner's approval.", ""]
    titles = (("overdue", "Past expiry and still present"), ("stopped_databases", "Stopped databases (AWS restarts them)"),
              ("due", f"Expiring within {WARN_DAYS} days"), ("temporary_incomplete", "Temporary resources missing details"),
              ("protected", "Past or near expiry but under a retention tag"))
    for key, title in titles:
        rows = findings[key]
        lines.append(f"## {title}: {len(rows)}")
        lines += [f"- {r.kind} `{r.identifier}` ({r.region}), owner {r.tags.get('owner') or 'UNKNOWN'}: {note}"
                  for r, note in rows]
        lines.append("")
    if findings["overdue"]:
        lines += ["## Proposed cleanup (not executed)",
                  "For each overdue resource: confirm the owner, confirm nothing depends on it, take a final "
                  "snapshot where one is possible, then request approval to remove it. An owner may instead "
                  "set a new expiry date with a reason.", ""]
    counts = {}
    for resource, _ in findings["unowned"]:
        counts[resource.kind] = counts.get(resource.kind, 0) + 1
    lines.append(f"## Resources with no Owner tag: {len(findings['unowned'])}")
    lines += [f"- {kind}: {count}" for kind, count in sorted(counts.items())]
    lines.append("")
    if costs:
        lines += ["## Spend, last 7 days against the 7 before (USD, before tax)", "",
                  "| Service | Previous | Last 7 days |", "|---|---|---|"]
        lines += [f"| {name} | {pair[0]:.2f} | {pair[1]:.2f} |"
                  for name, pair in sorted(costs["services"].items(), key=lambda kv: -kv[1][1]) if max(pair) >= 1]
        lines += ["", "### By Application tag (shared and untagged spend is not split)", "",
                  "| Tag | Previous | Last 7 days |", "|---|---|---|"]
        lines += [f"| {name.split('$', 1)[-1] or 'untagged'} | {pair[0]:.2f} | {pair[1]:.2f} |"
                  for name, pair in sorted(costs["projects"].items(), key=lambda kv: -kv[1][1]) if max(pair) >= 1]
        lines += ["", f"Unexpected increases: {', '.join(costs['spikes']) or 'none'}", ""]
    if errors:
        lines += ["## Not checked (treat this report as incomplete)"] + [f"- {e}" for e in errors]
    return "\n".join(lines) + "\n"


def exit_status(findings, costs, errors):
    if errors:
        return 2
    if findings["overdue"] or findings["stopped_databases"] or (costs and costs["spikes"]):
        return 1
    return 0


def main(argv=None, aws=None, today=None):
    parser = argparse.ArgumentParser(description="Read-only AWS expiry, ownership and cost report.")
    parser.add_argument("--region", action="append", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--no-cost", action="store_true", help="skip Cost Explorer (it charges per request)")
    args = parser.parse_args(argv)
    aws = aws or Aws()
    today = today or dt.datetime.now(dt.timezone.utc).date()

    resources, errors = [], []
    for region in args.region:
        found, failed = collect(aws, region)
        resources += found
        errors += failed
    costs = None
    if not args.no_cost:
        try:
            costs = cost_summary(aws, today)
        except (AwsError, KeyError, ValueError) as error:
            errors.append(f"Cost Explorer: {error}")
    findings = classify(resources, today)
    with open(args.output, "w", encoding="utf-8") as handle:
        handle.write(render(findings, costs, errors, today))
    return exit_status(findings, costs, errors)


if __name__ == "__main__":
    sys.exit(main())
