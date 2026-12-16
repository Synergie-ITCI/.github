"""Exact certification for the read-only Scholarships PR #143 asset preflight."""

EXPECTED_REPOSITORY = "Synergie-ITCI/scholarships"
EXPECTED_PR = 143
EXPECTED_BASE = "main"
EXPECTED_BRANCH = "fix/scholarships-gate-d-asset-preflight"
EXPECTED_HEAD = "c8f46926b5ad5676ae701fb0e3e1145ae4ce497d"
EXPECTED_FILES = {
    ".github/workflows/scholarships-asset-preflight.yml": "7027ee762c45d20f0a2a12f9819b1f709548e4f51406752c8a5b44e3781f106d",
    "deploy/scholarships-asset-preflight-policy.json": "3afbf722b8dda57770206b5c0366cbfd48099627fb8373bb4e34abc59eab3324",
    "deploy/scholarships-asset-preflight-trust.json": "61ebe4b27349b22afcedab267eb2fd963955d964addeb1414406e3b41e56ee8e",
}


def verify(repository, pr_number, base_ref, head_ref, head_sha, changed_files, file_digests):
    """Reject every PR or content change outside the certified preflight tuple."""
    failures = []
    if (repository, pr_number, base_ref, head_ref, head_sha) != (
        EXPECTED_REPOSITORY, EXPECTED_PR, EXPECTED_BASE, EXPECTED_BRANCH, EXPECTED_HEAD
    ):
        failures.append("preflight PR identity differs from certified tuple")
    if set(changed_files) != set(EXPECTED_FILES):
        failures.append("preflight changed-file set differs from certified set")
    if file_digests != EXPECTED_FILES:
        failures.append("preflight file contents differ from certified digests")
    return failures
