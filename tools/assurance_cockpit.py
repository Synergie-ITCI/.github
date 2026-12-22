"""Render a private, read-only assurance report from existing evidence snapshots."""

import argparse
import html
import json
from datetime import datetime, timezone
from pathlib import Path


def check_state(candidate, now, max_age_seconds=21600):
    """Only exact-head, current required checks can make a candidate ready."""
    head = candidate.get("head_sha")
    checks = candidate.get("required_checks")
    expected = candidate.get("expected_checks")
    if not head or not isinstance(checks, list) or not checks or not isinstance(expected, list) or not expected:
        return "UNKNOWN"
    try:
        observed = datetime.fromisoformat(candidate["observed_at"].replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return "UNKNOWN"
    if observed.tzinfo is None or not 0 <= (now - observed).total_seconds() <= max_age_seconds:
        return "UNKNOWN"
    if (any(not isinstance(c, dict) or not isinstance(c.get("name"), str) for c in checks)
            or any(not isinstance(name, str) for name in expected)
            or len(checks) != len(expected)
            or sorted(c["name"] for c in checks) != sorted(expected)):
        return "UNKNOWN"
    if any(c.get("sha") != head for c in checks):
        return "UNKNOWN"
    if any(c.get("conclusion") == "failure" for c in checks):
        return "BLOCKED"
    if any(c.get("conclusion") != "success" for c in checks):
        return "UNKNOWN"
    return "QA_REPORTED"


def render(register, boundaries, evidence, now):
    active = {}
    for pr in boundaries.get("items", []):
        active.setdefault(pr["repository"].lower(), []).append(pr)
    rows = []
    for repo in register["repositories"]:
        name = repo["repository"]
        raw_candidate = evidence.get(name, {})
        candidate = dict(raw_candidate) if isinstance(raw_candidate, dict) else {}
        candidate["expected_checks"] = repo.get("required_checks", [])
        rows.append({
            "repository": name,
            "url": repo["url"],
            "default_branch": repo["default_branch"],
            "production_relevance": repo["production_relevance"],
            "central_pr_qa": repo["central_pr_qa"],
            "open_pr_count": len(active.get(name.lower(), [])),
            "candidate_head": candidate.get("head_sha") or "UNKNOWN",
            "qa_state": check_state(candidate, now),
            "deployed_sha": "UNKNOWN",  # No authoritative runtime feed in this pilot.
        })
    return {"observed_at": now.isoformat(), "source": "read-only GitHub snapshots",
            "repository_count": len(rows), "repositories": rows,
            "limitations": ["PR search and governance snapshots may age; refresh before decisions.",
                            "QA_REPORTED is unauthenticated snapshot evidence; it does not mean approved, staged, deployed, or healthy.",
                            "Production deployment is UNKNOWN without an authoritative runtime receipt."]}


def to_html(report):
    e = lambda value: html.escape(str(value), quote=True)
    body = []
    for row in report["repositories"]:
        url = row.get("url", "")
        name = e(row["repository"])
        if url.startswith("https://github.com/Synergie-ITCI/"):
            name = f'<a href="{e(url)}">{name}</a>'
        cells = [name] + [e(row[key]) for key in
                          ("open_pr_count", "central_pr_qa", "qa_state", "deployed_sha")]
        body.append("<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>")
    return ("<!doctype html><html lang=\"en\"><meta charset=\"utf-8\">"
            "<title>Synergie assurance cockpit</title><h1>Synergie assurance cockpit</h1>"
            f"<p>Observed {e(report['observed_at'])}. Read-only evidence; production unknown.</p>"
            "<table border=\"1\"><thead><tr><th>Repository</th><th>Open PRs</th>"
            "<th>Central QA caller</th><th>Candidate QA</th><th>Deployed SHA</th></tr></thead><tbody>"
            + "".join(body) + "</tbody></table></html>\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", type=Path, required=True)
    parser.add_argument("--open-prs", type=Path, required=True)
    parser.add_argument("--checks", type=Path, help="Optional exact-head required-check evidence JSON")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    load = lambda path: json.loads(path.read_text())
    evidence = load(args.checks) if args.checks else {}
    report = render(load(args.register), load(args.open_prs), evidence, datetime.now(timezone.utc))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "cockpit.json").write_text(json.dumps(report, indent=2) + "\n")
    (args.output_dir / "cockpit.html").write_text(to_html(report))
    print(f"Rendered {report['repository_count']} repositories; no production state inferred")


if __name__ == "__main__":
    main()
