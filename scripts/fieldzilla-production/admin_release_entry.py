"""C4: fail-closed release entry for the volunteer-CSV Admin-only overlap.

Pure data plus pure verifiers. No AWS, no network of its own (GitHub reads are
injected). Every identity that does not exist yet is None; a None makes the entry
ineligible and every consumer refuses (missing eligible artifacts fail closed).
The API-first order is enforced by pinning the API digest/task definition to the
candidate API release: Admin cannot start while production still runs the old API.
"""
from __future__ import annotations

import ast
import re

CSV_PR = 1434          # the merged release PR (re-keyed 1 Jan 2027 from the open draft #1428, which is never a release identity)
ACCOUNT = "918870682888"
REGION = "ap-south-1"
ECR = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/synergie/fieldzilla"
PRIOR_ADMIN_REPOSITORY = ECR + "/staging/admin-web"      # where live Admin :79 actually pulls from
CANDIDATE_ADMIN_REPOSITORY = ECR + "/production/admin-web"  # the route's own repository (ADMIN_REPOSITORY)
TD = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/"

# Facts read from production on 31 Dec 2026 (read-only). Fields set to None are filled by a
# reviewed central commit only after the artifact exists; until then the entry refuses.
ENTRY = {
    "promotion_pr": CSV_PR,
    "head_sha": "cc00e91228fdf1f1424e8e292bbeb9e5f73980b1", "base_sha": "36f9221b817462d658eb153ee378d3f6c4aec169", "merge_sha": "cb13c4cf6e67aae67350ea514c8ae10ef710b2fb",   # merged PR #1434 (equal to csv_image_scope.IDENTITY; a test asserts it)
    "prior_admin_source": "b0f9c5b7d9b79e3f8de22b7f6630acd0097eeacf",
    "prior_admin_task_definition": TD + "fieldzilla-production-admin-web:79",
    "prior_admin_digest": "sha256:c35cc0c41d1463a712160cd0103877f2c9a05f3b233aaeee3e1101d4feaa3f22",
    "worker_task_definition": TD + "fieldzilla-production-worker:14",
    "worker_digest": "sha256:0710d90305f062cd8fe06ebe5ed39fbaf2b0cbaf5f2254121697ee92eb86f7a8",
    "admin_digest": None,                                            # candidate image in production/admin-web
    "api_digest": None, "api_task_definition": None,                 # candidate API after the API-only release
    "expected_admin_files": (
        "apps/admin-web/src/analytics/DashboardSetup.test.tsx",
        "apps/admin-web/src/analytics/DashboardSetup.tsx",
        "apps/admin-web/src/analytics/ExportConfiguration.tsx",
        "apps/admin-web/src/features.ts",
    ),
}
PENDING_KEYS = ("head_sha", "base_sha", "merge_sha", "admin_digest", "api_digest", "api_task_definition")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


class EntryError(RuntimeError):
    """The CSV Admin entry is not eligible or a fact differs."""


def _need(ok: bool, message: str) -> None:
    if not ok:
        raise EntryError(message)


def missing(entry: dict = ENTRY) -> list[str]:
    return [key for key in PENDING_KEYS if entry.get(key) is None]


def require_ready(entry: dict = ENTRY) -> None:
    gone = missing(entry)
    _need(not gone, "CSV Admin entry has no eligible artifacts yet: " + ", ".join(gone))
    for key in ("head_sha", "base_sha", "merge_sha", "prior_admin_source"):
        _need(isinstance(entry[key], str) and SHA.fullmatch(entry[key]) is not None, f"{key} is not an exact SHA")
    for key in ("admin_digest", "api_digest", "prior_admin_digest", "worker_digest"):
        _need(isinstance(entry[key], str) and DIGEST.fullmatch(entry[key]) is not None, f"{key} is not an immutable digest")
    _need(entry["admin_digest"] != entry["prior_admin_digest"], "Admin replacement digest must differ")
    _need(entry["api_task_definition"] != "" and entry["api_task_definition"].startswith(TD + "fieldzilla-production-api:"),
          "API task definition identity differs")
    _need(entry["api_task_definition"] != TD + "fieldzilla-production-api:96",
          "API has not been replaced by the candidate release (API-first)")


def validate_manifest(manifest: dict, entry: dict = ENTRY) -> None:
    """Called from admin_only_rollout.validate_manifest after the generic shape checks."""
    require_ready(entry)
    _need(manifest["promotion_pr"] == CSV_PR, "Promotion PR differs")
    _need((manifest["head_sha"], manifest["source_sha"]) == (entry["head_sha"], entry["merge_sha"]),
          "Reviewed head or identical-tree merge differs")
    _need(manifest["admin_digest"] == entry["admin_digest"]
          and manifest["prior_admin_digest"] == entry["prior_admin_digest"]
          and manifest["api_digest"] == entry["api_digest"]
          and manifest["worker_digest"] == entry["worker_digest"],
          "CSV candidate, rollback, API, or Worker digest differs")
    _need(manifest["prior_admin_task_definition"] == entry["prior_admin_task_definition"]
          and manifest["api_task_definition"] == entry["api_task_definition"]
          and manifest["worker_task_definition"] == entry["worker_task_definition"],
          "CSV release requires Admin :79, the candidate API, and Worker :14")
    # API and Worker share the host that Admin's replacement must land on.
    _need(manifest["api_host"] == manifest["new_host"], "CSV release requires API and Worker on the second host")


def verify_source(github_api, repository: str, manifest: dict, entry: dict = ENTRY) -> None:
    """Merged-tree identity plus the Admin span rule. github_api(path) -> dict."""
    require_ready(entry)
    pr = github_api(f"repos/{repository}/pulls/{CSV_PR}")
    _need(pr.get("state") == "closed" and pr.get("merged") is True
          and pr.get("head", {}).get("sha") == entry["head_sha"]
          and pr.get("base", {}).get("sha") == entry["base_sha"]
          and pr.get("merge_commit_sha") == entry["merge_sha"],
          "Exact Admin-only reviewed and merged identity differs")
    head = github_api(f"repos/{repository}/git/commits/{entry['head_sha']}")
    merge = github_api(f"repos/{repository}/git/commits/{entry['merge_sha']}")
    _need(head.get("tree", {}).get("sha") == merge.get("tree", {}).get("sha")
          and [row.get("sha") for row in merge.get("parents", [])] == [entry["base_sha"], entry["head_sha"]],
          "QA-reviewed head and deployed merge trees differ")
    compare = github_api(f"repos/{repository}/compare/{entry['prior_admin_source']}...{entry['merge_sha']}")
    files = compare.get("files", [])
    _need(compare.get("status") == "ahead" and compare.get("behind_by") == 0
          and 0 < len(files) < 300 and compare.get("total_commits", 0) < 250,
          "Admin source comparison is not a complete forward span")
    changed = sorted(row["filename"] for row in files if row.get("filename", "").startswith("apps/admin-web/"))
    _need(changed == sorted(entry["expected_admin_files"]), "Admin-web changed files differ from the reviewed set")
    _need(all(row.get("status") != "removed" for row in files if row["filename"].startswith("apps/admin-web/")),
          "Admin-web file removal is not covered")


# ---- exact-source compatibility analysis (used by tests on exact candidate sources) -------------

def api_accepted_ids(dashboard_config_source: str) -> set[str]:
    tree = ast.parse(dashboard_config_source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "DashboardLayout":
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and getattr(stmt.target, "id", "") == "navigation_items":
                    values = {n.value for n in ast.walk(stmt.annotation) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
                    values.discard("DashboardLayout")
                    return values
    raise EntryError("navigation_items annotation not found")


def admin_navigation_ids(features_source: str) -> list[str]:
    start = features_source.index("export const navigation")
    end = features_source.index("\n];", start)
    return re.findall(r'\{ id: "([a-z0-9-]+)"', features_source[start:end])


def admin_audience_ids(features_source: str) -> list[str]:
    """Ids a Dashboard-setup menu can offer: all navigation ids on old Admin; the filtered set on new Admin."""
    nav = admin_navigation_ids(features_source)
    marker = "export const dashboardAudienceNavigationIds = ["
    if marker not in features_source:
        return nav
    block = features_source[features_source.index(marker) + len(marker):]
    block = block[:block.index("] as const")]
    allowed = set(re.findall(r'"([a-z0-9-]+)"', block))
    return [item for item in nav if item in allowed]


def compatibility(old_api: str, new_api: str, old_admin: str, new_admin: str) -> dict:
    """Failure sets (offered by Admin but rejected by the API) for the four pairings."""
    oa, na = api_accepted_ids(old_api), api_accepted_ids(new_api)
    ou, nu = set(admin_audience_ids(old_admin)), set(admin_audience_ids(new_admin))
    return {
        "old_admin_old_api": ou - oa, "old_admin_new_api": ou - na,
        "new_admin_new_api": nu - na, "new_admin_old_api": nu - oa,
    }
