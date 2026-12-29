"""Exact reviewed Telemedicine PR #90 staging assets and their one promotion.

This contract affects only the Deployment Risk gate. It grants no merge,
framework publication, staging provisioning, Gate C, or Gate D authority.
"""

REPOSITORY = "Synergie-ITCI/telemedicine-bridgestone"
SOURCE_PR = 90
SOURCE_BASE_REF = "development"
SOURCE_BASE_SHA = "3d241a666d09f774346bc5389ef56ef7b3849948"
SOURCE_HEAD_REF = "codex/gate-d-recovery-20261228"
SOURCE_HEAD_SHA = "bc8c917b6b4507c3bca2b8ad76f6c371acd76dfa"
PROMOTION_BASE_REF = "staging"
PROMOTION_BASE_SHA = "8446a921faba5d7e702a055d7f1d54cc2d908470"
PROMOTION_HEAD_REF = "development"
PROMOTION_PR = 91
PROMOTION_HEAD_SHA = "b1cc06ad4b4ed20f7ab643b0912340b835874369"
WORKFLOW = ".github/workflows/staging-acceptance.yml"

# SHA-256 of every file in PR #90's reviewed development diff. Requiring the
# complete set prevents a production workflow or another deployment asset from
# travelling under this narrow certification.
REVIEWED_FILES = {
    ".github/synergie-recovery.yml": "86194ec256e3a3290a3ecbbe028d7240c889062cbe86d684649ff701ff73c54e",
    WORKFLOW: "8e12b4acfc4904512eb28335fe7b3cd4f3b2191dfa1e45354e177b7be0d0bc50",
    "deploy/staging/README.md": "71017ba3db757cd0120e4742840086a5324c196653311291f0e11c02c66af0f9",
    "deploy/staging/acceptance.sh": "225524e29167670ff965c8c6a5f07ee709327f8f3334ddbbbf58edcfe56ec1ff",
    "deploy/staging/bootstrap-host.sh": "1095884bcb89fe3f46f61f8b92617d1861b607b1a30293dbf2140ddbbace30eb",
    "deploy/staging/infrastructure.yml": "b3787448e4935533dd7c2ce9565c065b645c315d30308e84cca9fd929eed7327",
    "deploy/staging/verify-migration.php": "64d0c29b4069e22db7ae2d14d2a380a590e23983e181109f528a1b60aa5b27f2",
    "docs/runbooks/recovery-rehearsal-2026-12-29-second.md": "203337d37d527a7c42d3310a06e52061ef308a02460b368f6caff0267334ef69",
    "docs/runbooks/recovery-rehearsal-2026-12-29.md": "f4202a06a81acb06046c1c2c54d3cc345e17998cf82fd47381d740aad6c9d2c2",
    "docs/runbooks/recovery.md": "c9cb74c2c51359092be6342c80b3544ccd3789d3b96eb0f83b10d1d041335b2a",
    "docs/runbooks/telemedicine-apache-vhost.conf": "e2865279bec8c9d9feb996fdd276bb28626432160885c576e7feb8dcf7d5c073",
    "tests/Feature/StagingSoftDeleteAcceptanceTest.php": "57411100017508fb6c99ada7178c3c6446d53e052b6a9ef5ce07b1170e0dce1c",
    "tests/TestCase.php": "817d0822f76dcce2559eed927413fcab9b3bea38ea877ef4d3113a82b582b875",
}


def applies(repository, pr_number, base_ref, head_ref):
    """Limit this review to PR #90 or its development-to-staging promotion."""
    return repository == REPOSITORY and (
        (pr_number == SOURCE_PR and base_ref == SOURCE_BASE_REF and head_ref == SOURCE_HEAD_REF)
        or (base_ref == PROMOTION_BASE_REF and head_ref == PROMOTION_HEAD_REF)
    )


def verify(repository, pr_number, base_ref, base_sha, head_ref, head_sha,
           changed_files, file_digests, staging_workflow_safe,
           direct_changed_files=None, direct_file_digests=None,
           merge_tree_matches_head=False):
    failures = []
    if repository != REPOSITORY:
        failures.append("repository differs from reviewed Telemedicine repository")
    source = (
        pr_number == SOURCE_PR
        and base_ref == SOURCE_BASE_REF
        and base_sha == SOURCE_BASE_SHA
        and head_ref == SOURCE_HEAD_REF
        and head_sha == SOURCE_HEAD_SHA
    )
    promotion = (
        pr_number == PROMOTION_PR
        and base_ref == PROMOTION_BASE_REF
        and base_sha == PROMOTION_BASE_SHA
        and head_ref == PROMOTION_HEAD_REF
        and head_sha == PROMOTION_HEAD_SHA
    )
    if not (source or promotion):
        failures.append("PR or promotion identity differs from reviewed scope")
    if source:
        if set(changed_files) != set(REVIEWED_FILES) or len(changed_files) != len(REVIEWED_FILES):
            failures.append("changed-file set differs from reviewed PR #90")
        if file_digests != REVIEWED_FILES:
            failures.append("one or more reviewed file SHA-256 digests differ")
    elif promotion:
        # The long-lived branches have a divergent merge base, so the PR's
        # three-dot history includes already-present files. Certify only the
        # exact current base-to-head tree change, and require the merge result
        # to equal the certified head tree.
        if not set(REVIEWED_FILES).issubset(set(changed_files)):
            failures.append("promotion PR omits reviewed files")
        if (direct_changed_files is None or set(direct_changed_files) != set(REVIEWED_FILES)
                or len(direct_changed_files) != len(REVIEWED_FILES)):
            failures.append("promotion tip-to-tip changed-file set differs from reviewed PR #90")
        if direct_file_digests != REVIEWED_FILES:
            failures.append("promotion tip-to-tip file SHA-256 digests differ")
        if not merge_tree_matches_head:
            failures.append("promotion merge tree does not equal reviewed head tree")
    if not staging_workflow_safe:
        failures.append("staging workflow no longer has the approved staging-only shape")
    return failures
