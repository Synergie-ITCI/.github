"""Validate the centrally reviewed release pin and its live tag protection."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

from pr_qa import parse_workflow_yaml

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "Synergie-ITCI/.github"
PIN = "PR_QA_FRAMEWORK_RELEASE"
RELEASE_RE = re.compile(r"pr-qa-v1-rc([1-9][0-9]*)")
EVIDENCE_HEADER = "SYNERGIE_PR_QA_RELEASE_EVIDENCE_V1"
MAIN_BRANCH = "main"
RELEASE_SOURCE_ANNOTATED_TAG = "annotated-tag"
RELEASE_SOURCE_LEGACY_REGISTRY = "legacy-registry"
PROTECTION_MODE_LEGACY_EXACT = "legacy_exact"
PROTECTION_MODE_WILDCARD_NAMESPACE = "wildcard_namespace"
PROTECTION_MODE_REQUIRED_FROM = 173
ALLOWED_RELEASE_WORKFLOW_PATHS = {".github/workflows/pr-qa-release.yml"}
ALLOWED_RELEASE_ACTORS = {"SaurabhVermaIN"}
REQUIRED_RELEASE_CHECKS = {
    "Architecture Governance",
    "pr-qa / Pull Request Quality Assurance",
}


def validate_workflow(workflow: str, manifest: dict) -> tuple[str, dict]:
    """Require runtime active-release resolution and preserve trusted checkout boundaries."""
    # The dependency-free YAML reader supports block scalars without chomping
    # suffixes. These suffixes affect trailing newlines, not checkout identities.
    normalized = re.sub(r"(?m)(:\s*[|>])[-+](\s*)$", r"\1\2", workflow)
    parsed = parse_workflow_yaml(normalized)
    if manifest.get("version") != 1 or manifest.get("repository") != REPOSITORY:
        raise ValueError("Invalid central release manifest")
    resolver_steps = [step for step in parsed.get("jobs", {}).get("detect", {}).get("steps", [])
                      if step.get("id") == "active-framework"]
    if (len(resolver_steps) != 1
            or resolver_steps[0].get("run", "").strip()
            != "python3 .pr-qa-release-resolver/pr-qa/release_pin.py --resolve-for-consumer"):
        raise ValueError("Consumer release selection must use the central resolver")
    release, entry = active_release_from_manifest(manifest)
    if not re.fullmatch(r"[0-9a-f]{40}", entry.get("commit", "")):
        raise ValueError("Release must bind an exact commit")
    if type(entry.get("ruleset_id")) is not int or entry["ruleset_id"] < 1:
        raise ValueError("Release must bind a tag-protection ruleset")
    if not entry.get("ruleset_updated_at") or entry.get("bypass_actors") != []:
        raise ValueError("Release requires reviewed no-bypass ruleset evidence")
    if "framework-ref" in workflow:
        raise ValueError("Framework overrides are forbidden")
    jobs = parsed.get("jobs", {})
    if jobs.get("detect", {}).get("outputs", {}).get("framework_commit") != "${{ steps.active-framework.outputs.commit }}":
        raise ValueError("Detector must carry the exact resolved framework commit")
    qa_steps = jobs.get("qa", {}).get("steps", [])
    names = [step.get("name") for step in qa_steps]
    required_order = ["Checkout central PR QA release resolver", "Verify detector framework identity",
                      "Checkout immutable central PR QA framework", "Confirm checked-out framework commit"]
    try:
        positions = [names.index(name) for name in required_order]
    except ValueError as exc:
        raise ValueError("QA must verify the detector framework identity before use") from exc
    if positions != sorted(positions):
        raise ValueError("QA framework verification must precede framework use")
    verifier = qa_steps[positions[1]]
    if (
        verifier.get("if") != "github.repository != 'Synergie-ITCI/.github'"
        or verifier.get("env", {}).get("DETECTED_RELEASE") != "${{ needs.detect.outputs.framework_release }}"
        or verifier.get("env", {}).get("DETECTED_COMMIT") != "${{ needs.detect.outputs.framework_commit }}"
        or '.pr-qa-release-resolver/pr-qa/release_pin.py' not in verifier.get("run", "")
        or '--verify-bound "$DETECTED_RELEASE" --commit "$DETECTED_COMMIT"' not in verifier.get("run", "")
    ):
        raise ValueError("QA must verify the exact detector release and commit")
    confirmation = qa_steps[positions[3]]
    if (confirmation.get("if") != "github.repository != 'Synergie-ITCI/.github'"
            or confirmation.get("env", {}).get("DETECTED_COMMIT") != "${{ needs.detect.outputs.framework_commit }}"
            or 'git -C .pr-qa-framework rev-parse HEAD' not in confirmation.get("run", "")):
        raise ValueError("QA must confirm the checked-out framework commit")
    resolver_checkout_count = 0
    framework_checkout_refs: list[object] = []
    for job in jobs.values():
        if PIN in job.get("env", {}):
            raise ValueError("Job framework override is forbidden")
        for step in job.get("steps", []):
            if PIN in step.get("env", {}) and step.get("env", {}).get(PIN) != "${{ needs.detect.outputs.framework_release }}":
                raise ValueError("Step framework override is forbidden")
            if PIN in step.get("run", ""):
                raise ValueError("Shell framework override is forbidden")
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                settings = step.get("with", {})
                if str(settings.get("persist-credentials")).lower() != "false":
                    raise ValueError("Checkout credentials must not persist")
                if any(key in settings for key in ("token", "ssh-key")):
                    raise ValueError("Custom checkout credentials are forbidden")
                if settings.get("repository") == REPOSITORY:
                    if settings.get("path") == ".pr-qa-release-resolver":
                        resolver_checkout_count += 1
                        if settings.get("ref") != "${{ job.workflow_sha || github.workflow_sha }}":
                            raise ValueError("Release resolver checkout must use the running workflow SHA")
                    elif settings.get("path") == ".pr-qa-framework":
                        framework_checkout_refs.append(settings.get("ref"))
                    else:
                        raise ValueError("Unexpected framework checkout path")
    if resolver_checkout_count != 2:
        raise ValueError("Release resolver must be checked out once in each job")
    if framework_checkout_refs != ["${{ steps.active-framework.outputs.release }}", "${{ needs.detect.outputs.framework_release }}"]:
        raise ValueError("Framework checkouts must use the resolved active immutable release")
    return release, entry


def active_release_from_manifest(manifest: dict) -> tuple[str, dict]:
    releases = manifest.get("releases", {})
    candidates: list[tuple[int, str, dict]] = []
    if isinstance(releases, dict):
        for release, entry in releases.items():
            match = RELEASE_RE.fullmatch(str(release))
            if match and isinstance(entry, dict):
                candidates.append((int(match.group(1)), release, entry))
    if not candidates:
        raise ValueError("Framework release is not registered")
    _, release, entry = max(candidates)
    return release, entry


def release_number(release: str) -> int:
    match = RELEASE_RE.fullmatch(release)
    if not match:
        raise ValueError("Invalid PR-QA release name")
    return int(match.group(1))


def protection_mode(release: str, entry: dict) -> str:
    """Require explicit protection declarations for the rc173 bridge and later."""
    declared = entry.get("protection_mode")
    if declared in {PROTECTION_MODE_LEGACY_EXACT, PROTECTION_MODE_WILDCARD_NAMESPACE}:
        return declared
    if release_number(release) < PROTECTION_MODE_REQUIRED_FROM:
        return PROTECTION_MODE_LEGACY_EXACT
    raise ValueError("Release evidence must declare protection_mode")


def wildcard_policy_snapshot(policy: dict) -> dict:
    return {
        "ruleset_id": policy.get("ruleset_id"),
        "target": policy.get("target"),
        "enforcement": policy.get("enforcement"),
        "include": policy.get("include"),
        "exclude": policy.get("exclude"),
        "repository_include": policy.get("repository_include"),
        "repository_exclude": policy.get("repository_exclude"),
        "repository_protected": policy.get("repository_protected"),
        "rules": sorted(policy.get("rules", [])),
        "bypass_actors": policy.get("bypass_actors"),
    }


def ruleset_config_fingerprint(snapshot: dict) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


# Exact reviewed tag namespaces the central ruleset may protect. The FieldZilla executor
# namespace was added on 24 Dec 2026; any other include list still fails closed.
APPROVED_NAMESPACE_INCLUDES = (
    ["refs/tags/pr-qa-v1-rc*"],
    ["refs/tags/pr-qa-v1-rc*", "refs/tags/fieldzilla-exec-v*"],
)


def _valid_policy_entry(policy: dict) -> dict:
    snapshot = wildcard_policy_snapshot(policy)
    if (
        policy.get("config_fingerprint") != ruleset_config_fingerprint(snapshot)
        or policy.get("bypass_actors") != []
        or policy.get("repository_include") != [".github"]
        or policy.get("repository_exclude") != []
        or policy.get("repository_protected") is not False
        or policy.get("target") != "tag"
        or policy.get("enforcement") != "active"
        or policy.get("include") not in APPROVED_NAMESPACE_INCLUDES
        or policy.get("exclude") != []
        or not {"update", "deletion"}.issubset(set(policy.get("rules", [])))
        or not policy.get("ruleset_updated_at")
    ):
        raise ValueError("Wildcard ruleset policy is invalid or insufficiently scoped")
    return policy


def approved_wildcard_policy(release: str, entry: dict, manifest: dict | None) -> dict:
    """The approved snapshot a release's recorded evidence names, or the current one without a timestamp.

    Approved entries are history: exactly one per ruleset is marked `current` and the live ruleset
    must equal it. An older release verifies only against its own approved snapshot, and only
    while the current snapshot still protects its tag (checked by the caller).
    """
    namespace = (manifest or {}).get("tag_protection_policies", {}).get(
        PROTECTION_MODE_WILDCARD_NAMESPACE, {}
    )
    minimum = namespace.get("min_release_number")
    if type(minimum) is not int or release_number(release) < minimum:
        raise ValueError("wildcard_namespace is not approved for this release number")
    approved = [
        item for item in namespace.get("approved_rulesets", [])
        if isinstance(item, dict) and item.get("ruleset_id") == entry.get("ruleset_id")
    ]
    if not approved:
        raise ValueError("Wildcard ruleset is not approved by central policy")
    current = [item for item in approved if item.get("current") is True]
    if len(current) != 1 or any(
        item.get("current") not in (None, True, False) for item in approved
    ):
        raise ValueError("Wildcard ruleset must have exactly one current approved snapshot")
    _valid_policy_entry(current[0])
    wanted = entry.get("ruleset_updated_at")
    if not wanted:
        return current[0]
    matches = [item for item in approved if same_timestamp(item.get("ruleset_updated_at"), wanted)]
    if len(matches) != 1:
        raise ValueError("Wildcard ruleset is not approved by central policy")
    return _valid_policy_entry(matches[0])


class NotFound(ValueError):
    """GitHub answered HTTP 404 for this path: an authoritative absence, unlike a timeout or service error."""


def github_json(path: str, *, repository: str = REPOSITORY) -> dict:
    # These are read-only release/provenance checks. Retry only a recognized
    # transient HTTP/transport failure, never an identity/content mismatch.
    category = "unclassified"
    for attempt in range(3):
        try:
            result = subprocess.run(
                ["gh", "api", f"repos/{repository}/{path}"],
                capture_output=True, text=True, timeout=20, check=False,
            )
        except subprocess.TimeoutExpired:
            category, transient = "timeout", True
            result = None
        else:
            match = re.search(r"\bHTTP (429|500|502|503|504)\b", result.stderr)
            if match:
                category, transient = "HTTP " + match[1], True
            elif any(value in result.stderr.lower() for value in ("connection reset", "connection timed out", "tls handshake timeout")):
                category, transient = "transport", True
            else:
                category, transient = "unclassified", False
        if result is not None and result.returncode == 0:
            break
        if transient and attempt < 2:
            time.sleep(attempt + 1)
        else:
            break
    if result is not None and result.returncode and re.search(r"\bHTTP 404\b", result.stderr):
        raise NotFound("Not found: " + path)
    if result is None or result.returncode:
        raise ValueError("Live release verification unavailable (" + category + ")")
    return json.loads(result.stdout)


def github_list(path: str) -> list[dict]:
    result = subprocess.run(
        ["gh", "api", f"repos/{REPOSITORY}/{path}"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise ValueError("Live release verification unavailable")
    payload = json.loads(result.stdout)
    if not isinstance(payload, list):
        raise ValueError("Live release verification unavailable")
    return payload


def same_timestamp(actual: object, expected: object) -> bool:
    """Compare exact timezone-aware instants without discarding subsecond precision."""
    try:
        left = datetime.fromisoformat(actual)
        right = datetime.fromisoformat(expected)
        return left.tzinfo is not None and right.tzinfo is not None and left == right
    except (TypeError, ValueError):
        return False


def verify_live_release(
    release: str,
    entry: dict,
    lookup=github_json,
    manifest: dict | None = None,
) -> None:
    """Freshly verify tag resolution and exact, non-bypassable update/delete protection."""
    if not re.fullmatch(r"[0-9a-f]{40}", str(entry.get("commit", ""))):
        raise ValueError("Release must bind an exact commit")
    if type(entry.get("ruleset_id")) is not int or entry["ruleset_id"] < 1:
        raise ValueError("Release must bind a tag-protection ruleset")
    if not entry.get("ruleset_updated_at") or entry.get("bypass_actors") != []:
        raise ValueError("Release requires reviewed no-bypass ruleset evidence")
    ref = lookup(f"git/ref/tags/{release}")
    if ref.get("ref") != f"refs/tags/{release}":
        raise ValueError("Unexpected release reference")
    obj = ref["object"]
    if obj["type"] == "tag":
        obj = lookup(f"git/tags/{obj['sha']}")["object"]
    if obj.get("type") != "commit" or obj.get("sha") != entry["commit"]:
        raise ValueError("Release tag does not resolve to registered commit")
    mode = protection_mode(release, entry)
    if mode == PROTECTION_MODE_WILDCARD_NAMESPACE:
        evidence_policy = approved_wildcard_policy(release, entry, manifest)
        policy = approved_wildcard_policy(release, {"ruleset_id": entry["ruleset_id"]}, manifest)
        ruleset = lookup(f"rulesets/{entry['ruleset_id']}")
        ref_conditions = ruleset.get("conditions", {}).get("ref_name", {})
        includes = ref_conditions.get("include", [])
        excludes = ref_conditions.get("exclude", [])
        release_ref = f"refs/tags/{release}"
        repository = ruleset.get("conditions", {}).get("repository_name")
        full_visibility = repository is not None and "bypass_actors" in ruleset
        if full_visibility:
            live_snapshot = {
                "ruleset_id": ruleset.get("id"),
                "target": ruleset.get("target"),
                "enforcement": ruleset.get("enforcement"),
                "include": includes,
                "exclude": excludes,
                "repository_include": repository.get("include"),
                "repository_exclude": repository.get("exclude"),
                "repository_protected": repository.get("protected"),
                "rules": sorted(rule.get("type") for rule in ruleset.get("rules", [])),
                "bypass_actors": ruleset.get("bypass_actors"),
            }
            fingerprint_matches = (
                ruleset_config_fingerprint(live_snapshot) == policy["config_fingerprint"]
            )
        else:
            # Repository-scoped responses omit organization-only fields. The
            # exact reviewed timestamp binds the privileged policy snapshot;
            # any scope or bypass edit changes updated_at and fails closed.
            fingerprint_matches = same_timestamp(
                ruleset.get("updated_at"), policy["ruleset_updated_at"]
            )
        checks = {
            "ruleset_id": ruleset.get("id") == policy["ruleset_id"],
            "tag_target": ruleset.get("target") == "tag",
            "active": ruleset.get("enforcement") == "active",
            "reviewed_timestamp": same_timestamp(
                ruleset.get("updated_at"), policy["ruleset_updated_at"]
            ),
            "evidence_timestamp": same_timestamp(
                entry.get("ruleset_updated_at"), evidence_policy["ruleset_updated_at"]
            ),
            "evidence_snapshot_covers_tag": any(
                fnmatch.fnmatchcase(release_ref, pattern) for pattern in evidence_policy["include"]
            ) and {"update", "deletion"}.issubset(set(evidence_policy["rules"])),
            "visible_bypass_empty": (
                "bypass_actors" not in ruleset or ruleset["bypass_actors"] == []
            ),
            "include_matches": any(fnmatch.fnmatchcase(release_ref, pattern) for pattern in includes),
            "exclude_does_not_match": not any(
                fnmatch.fnmatchcase(release_ref, pattern) for pattern in excludes
            ),
            "approved_pattern": includes == policy["include"] and excludes == policy["exclude"],
            "repository_scope": (
                repository is None
                or (
                    repository.get("include") == [".github"]
                    and repository.get("exclude") == []
                    and repository.get("protected") is False
                )
            ),
            "update_delete_rules": {"update", "deletion"}.issubset(
                {rule.get("type") for rule in ruleset.get("rules", [])}
            ),
            "config_fingerprint": fingerprint_matches,
        }
        failed = ", ".join(name for name, passed in checks.items() if not passed)
        if failed:
            raise ValueError(f"Wildcard tag protection verification failed: {failed}")
        return

    ruleset = lookup(f"rulesets/{entry['ruleset_id']}")
    expected_refs = {"include": [f"refs/tags/{release}"], "exclude": []}
    if (
        ruleset.get("id") != entry["ruleset_id"]
        or ruleset.get("target") != "tag"
        or ruleset.get("enforcement") != "active"
        # GitHub omits bypass_actors for read-only tokens. Bind the reviewed
        # no-bypass snapshot to the exact live modification timestamp; any
        # ruleset change requires renewed privileged inspection and central review.
        or not same_timestamp(ruleset.get("updated_at"), entry["ruleset_updated_at"])
        or ("bypass_actors" in ruleset and ruleset["bypass_actors"] != [])
        or ruleset.get("conditions", {}).get("ref_name") != expected_refs
        or not {"update", "deletion"}.issubset(
            {rule.get("type") for rule in ruleset.get("rules", [])}
        )
    ):
        checks = {
            "ruleset_id": ruleset.get("id") == entry["ruleset_id"],
            "tag_target": ruleset.get("target") == "tag",
            "active": ruleset.get("enforcement") == "active",
            "reviewed_timestamp": same_timestamp(ruleset.get("updated_at"), entry["ruleset_updated_at"]),
            "visible_bypass_empty": "bypass_actors" not in ruleset or ruleset["bypass_actors"] == [],
            "exact_tag_scope": ruleset.get("conditions", {}).get("ref_name") == expected_refs,
            "update_delete_rules": {"update", "deletion"}.issubset(
                {rule.get("type") for rule in ruleset.get("rules", [])}
            ),
        }
        failed = ", ".join(name for name, passed in checks.items() if not passed)
        raise ValueError(
            f"Release tag protection verification failed: {failed}; "
            f"live updated_at={ruleset.get('updated_at')!r}"
        )


def verify_release_eligibility(
    commit: str,
    lookup=github_json,
    list_endpoint=github_list,
) -> None:
    """Require an exact governed main commit whose required checks already passed.

    Shared by the release provenance workflow (before a release can be evidenced)
    and by verification of an existing release, so a commit that would fail
    Architecture Governance as the newest release can never be released.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", str(commit)):
        raise ValueError("Release evidence must bind an exact 40-character commit")

    compare = lookup(f"compare/{commit}...{MAIN_BRANCH}")
    if compare.get("status") not in {"ahead", "identical"}:
        raise ValueError(f"Release commit is not reachable from protected {MAIN_BRANCH}")

    pulls = list_endpoint(f"commits/{commit}/pulls")
    merged_pr = next((
        pr
        for pr in pulls
        if (
        pr.get("merged_at")
        and pr.get("merge_commit_sha") == commit
        and pr.get("base", {}).get("ref") == MAIN_BRANCH
        and pr.get("base", {}).get("repo", {}).get("full_name") == REPOSITORY
        )
    ), None)
    if merged_pr is None:
        raise ValueError("Release commit is not a governed merged PR commit on main")

    check_shas = [commit]
    pr_head_sha = str(merged_pr.get("head", {}).get("sha", ""))
    if re.fullmatch(r"[0-9a-f]{40}", pr_head_sha) and pr_head_sha != commit:
        check_shas.append(pr_head_sha)
    successful_checks = set()
    for check_sha in check_shas:
        check_runs = lookup(f"commits/{check_sha}/check-runs").get("check_runs", [])
        successful_checks.update(
            run.get("name")
            for run in check_runs
            if run.get("status") == "completed" and run.get("conclusion") == "success"
        )
    missing_checks = sorted(REQUIRED_RELEASE_CHECKS - successful_checks)
    if missing_checks:
        raise ValueError("Release commit is missing required successful checks: " + ", ".join(missing_checks))



def verify_release_provenance(
    release: str,
    entry: dict,
    lookup=github_json,
    list_endpoint=github_list,
) -> None:
    """Require future tag-evidence releases to be backed by independent GitHub provenance."""
    commit = str(entry.get("commit", ""))
    verify_release_eligibility(commit, lookup, list_endpoint)
    workflow_run_id = entry.get("release_workflow_run_id")
    if type(workflow_run_id) is not int or workflow_run_id < 1:
        raise ValueError("Release evidence must bind an audited release workflow run")
    workflow_run = lookup(f"actions/runs/{workflow_run_id}")
    actor = (workflow_run.get("actor") or {}).get("login")
    if (
        workflow_run.get("status") != "completed"
        or workflow_run.get("conclusion") != "success"
        or workflow_run.get("head_sha") != commit
        or workflow_run.get("path") not in ALLOWED_RELEASE_WORKFLOW_PATHS
        or actor not in ALLOWED_RELEASE_ACTORS
    ):
        raise ValueError("Release workflow provenance verification failed")


def evidence_from_annotated_tag(release: str, ref: dict, lookup=github_json) -> dict | None:
    obj = ref.get("object", {})
    if obj.get("type") != "tag":
        return None
    tag = lookup(f"git/tags/{obj.get('sha', '')}")
    if tag.get("tag") != release:
        raise ValueError("Release evidence tag name mismatch")
    target = tag.get("object", {})
    if target.get("type") != "commit" or not re.fullmatch(r"[0-9a-f]{40}", str(target.get("sha", ""))):
        raise ValueError("Release evidence tag must target an exact commit")
    message = str(tag.get("message", "")).strip()
    if not message.startswith(EVIDENCE_HEADER + "\n"):
        raise ValueError("Release evidence tag is missing the required header")
    try:
        evidence = json.loads(message.split("\n", 1)[1])
    except json.JSONDecodeError as exc:
        raise ValueError("Release evidence is malformed") from exc
    if not isinstance(evidence, dict):
        raise ValueError("Release evidence is malformed")
    if evidence.get("release") != release:
        raise ValueError("Release evidence name mismatch")
    if evidence.get("commit") != target["sha"]:
        raise ValueError("Release evidence commit mismatch")
    if evidence.get("bypass_actors") != []:
        raise ValueError("Release evidence requires zero bypass actors")
    mode = protection_mode(release, evidence)
    return {
        "commit": evidence.get("commit", ""),
        "ruleset_id": evidence.get("ruleset_id"),
        "ruleset_updated_at": evidence.get("ruleset_updated_at", ""),
        "bypass_actors": evidence.get("bypass_actors", []),
        "protection_mode": mode,
        "release_workflow_run_id": evidence.get("release_workflow_run_id"),
        "_source": RELEASE_SOURCE_ANNOTATED_TAG,
    }


def resolve_active_release(
    manifest: dict | None = None,
    lookup=github_json,
    list_refs=github_list,
) -> tuple[str, dict]:
    refs = list_refs("git/matching-refs/tags/pr-qa-v1-rc")
    candidates: list[tuple[int, str, dict]] = []
    for ref in refs:
        release = str(ref.get("ref", "")).removeprefix("refs/tags/")
        if match := RELEASE_RE.fullmatch(release):
            candidates.append((int(match.group(1)), release, ref))
    if not candidates:
        raise ValueError("No verified active PR-QA release is available")
    newest_number = max(number for number, _, _ in candidates)
    newest = [(release, ref) for number, release, ref in candidates
              if number == newest_number]
    if len(newest) != 1:
        raise ValueError("Newest PR-QA release reference is ambiguous")
    release, ref = newest[0]

    manifest_releases = (manifest or {}).get("releases", {}) if isinstance(manifest, dict) else {}
    entry = None
    try:
        entry = evidence_from_annotated_tag(release, ref, lookup)
    except ValueError:
        legacy = manifest_releases.get(release) if isinstance(manifest_releases, dict) else None
        if not isinstance(legacy, dict):
            raise ValueError(f"Newest PR-QA release {release} has invalid immutable evidence") from None
    if entry is None and isinstance(manifest_releases, dict):
        legacy = manifest_releases.get(release)
        if isinstance(legacy, dict):
            entry = {**legacy, "_source": RELEASE_SOURCE_LEGACY_REGISTRY}
    if entry is None:
        raise ValueError(f"Newest PR-QA release {release} has invalid immutable evidence")
    verify_live_release(release, entry, lookup, manifest)
    if entry.get("_source") == RELEASE_SOURCE_ANNOTATED_TAG:
        verify_release_provenance(release, entry, lookup, list_refs)
    return release, entry


def verify_bound_release(
    release: str,
    commit: str,
    manifest: dict | None = None,
    lookup=github_json,
    list_refs=github_list,
) -> None:
    """Verify a detector's immutable release identity without selecting a newer release."""
    if not RELEASE_RE.fullmatch(release) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Rerun framework identity is missing or malformed; rerun the complete workflow")
    ref = lookup(f"git/ref/tags/{release}")
    if ref.get("ref") != f"refs/tags/{release}":
        raise ValueError("Rerun framework tag identity changed; rerun the complete workflow")
    try:
        entry = evidence_from_annotated_tag(release, ref, lookup)
    except ValueError as exc:
        raise ValueError("Rerun framework evidence is invalid; rerun the complete workflow") from exc
    if entry is None:
        legacy = (manifest or {}).get("releases", {}).get(release)
        if not isinstance(legacy, dict):
            raise ValueError("Rerun framework evidence is unavailable; rerun the complete workflow")
        entry = {**legacy, "_source": RELEASE_SOURCE_LEGACY_REGISTRY}
    if entry.get("commit") != commit:
        raise ValueError("Rerun framework commit differs from detector output; rerun the complete workflow")
    verify_live_release(release, entry, lookup, manifest)
    if entry.get("_source") == RELEASE_SOURCE_ANNOTATED_TAG:
        verify_release_provenance(release, entry, lookup, list_refs)


def resolve_consumer_release(
    manifest: dict,
    consumer: str,
    lookup=github_json,
    list_refs=github_list,
) -> tuple[str, dict]:
    """Use only centrally reviewed selection, then verify the exact immutable tag."""
    selection = manifest.get("consumer_release_selection")
    if not isinstance(selection, dict) or set(selection) != {"default", "repositories"}:
        raise ValueError("Central consumer release selection is unavailable")
    repositories = selection["repositories"]
    if not isinstance(repositories, dict) or not re.fullmatch(r"Synergie-ITCI/[A-Za-z0-9_.-]+", consumer):
        raise ValueError("Consumer repository identity is invalid")
    if not all(re.fullmatch(r"Synergie-ITCI/[A-Za-z0-9_.-]+", name) for name in repositories):
        raise ValueError("Central consumer release selection has an invalid repository")
    for name, candidate in [("default", selection["default"]), *repositories.items()]:
        if (not isinstance(candidate, dict) or set(candidate) != {"release", "commit"}
                or not RELEASE_RE.fullmatch(str(candidate.get("release")))
                or not re.fullmatch(r"[0-9a-f]{40}", str(candidate.get("commit")))):
            raise ValueError("Central consumer release selection has an invalid release")
    selected = repositories.get(consumer, selection["default"])
    verify_bound_release(selected["release"], selected["commit"], manifest, lookup, list_refs)
    return selected["release"], {"commit": selected["commit"]}


def write_github_output(release: str, entry: dict) -> None:
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"release={release}\n")
            handle.write(f"commit={entry['commit']}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--resolve-active", action="store_true")
    parser.add_argument("--resolve-for-consumer", action="store_true")
    parser.add_argument("--verify-bound", metavar="RELEASE")
    parser.add_argument("--commit")
    parser.add_argument("--check-eligibility", metavar="COMMIT")
    args = parser.parse_args()
    workflow = (ROOT / ".github/workflows/pr-qa.yml").read_text()
    manifest = json.loads((ROOT / "policy/framework-releases.json").read_text())
    validate_workflow(workflow, manifest)
    if args.check_eligibility:
        verify_release_eligibility(args.check_eligibility)
        print(f"Verified release eligibility of {args.check_eligibility}")
    elif args.verify_bound:
        if not args.commit:
            parser.error("--verify-bound requires --commit")
        verify_bound_release(args.verify_bound, args.commit, manifest)
        print(f"Verified bound release {args.verify_bound} at {args.commit}")
    elif args.resolve_for_consumer:
        release, entry = resolve_consumer_release(manifest, os.environ.get("GITHUB_REPOSITORY", ""))
        write_github_output(release, entry)
        print(f"Resolved approved release {release} at {entry['commit']}")
    elif args.resolve_active:
        release, entry = resolve_active_release(manifest)
        write_github_output(release, entry)
        print(f"Resolved active release {release} at {entry['commit']}")
    else:
        release, entry = resolve_active_release(manifest)
        print(f"Verified active release {release} at {entry['commit']}")
