"""Exact reviewed Telemedicine recovery publication assets for PR #95 and tooling PR #96.

Only Deployment Risk is classified; all other PR-QA, branch and release gates remain.
"""

REPOSITORY = "Synergie-ITCI/telemedicine-bridgestone"
SOURCE_PR = 95
SOURCE_BASE_REF = "development"
SOURCE_BASE_SHA = "16bb6399c7539a7dd63628bd7dd533439547065b"
SOURCE_HEAD_REF = "codex/recovery-package-plan-20261229"
SOURCE_HEAD_SHA = "5a210db0731646bf01ea3e275da91414ddf9e249"
TOOLING_PR = 96
TOOLING_BASE_REF = "main"
TOOLING_BASE_SHA = "af876e676ad9d1895108bd3c26c81f233ad84a6e"
TOOLING_HEAD_REF = "codex/recovery-package-tooling-main-20261230"
TOOLING_HEAD_SHA = "2b34f9df7128b339642b0d2a2e3d441eea856f2d"
REVIEWED_FILES = {
    '.github/synergie-governance.yml': '06dc60b21a4c56f153ef6b249d66502fb65e70b208e80ed84275801a3dc1e6ca',
    '.github/workflows/recovery-package.yml': 'b2daadb29d3ba568fbcf9a36415daee86ba56719ea24ce63e56c3d2b7e9d0084',
    '.github/workflows/recovery-publisher.yml': '4eae526ecb02e5f1747528b04a1f66968427554c20cd4b25bd0a9812a6e8011a',
    'deploy/recovery/build-package.sh': '190211dd864216271b0467b2da6010190e201abaf03df29444e08d4549b51aa4',
    'deploy/recovery/check-publication-approval.py': 'b14c4cd92e57e5ead0c5f7b3ff28451818feeb18449457777e06d3bc890cb4c1',
    'deploy/recovery/extract-approved-package.py': 'a133828e0e5c9c4f278fdbf5dd1a3ae87ea16cdfbf62cb8a25a3af70f9ec8e89',
    'deploy/recovery/package-storage.yml': '8f8280712cfd3628b9b5117b3a1a86800b2099b0630f1dd68ba2a0b13c797eaf',
    'deploy/recovery/publish-package.sh': 'a9454a83fb4e391b07d6056af7a43a02706585c0958afb992845bf4c50a3068d',
    'deploy/recovery/test-package-runtime.sh': '39b2a3fc11895f0653b1c6dc42eb166f38d69f263c460a2ccecbcfc5698792a8',
    'deploy/recovery/test-package-verification.py': '005e3cd87aafbadeb7f90eb93daa07b377c61fbeada6e7cfbfd19c425211a4a1',
    'deploy/recovery/verify-package.py': '6f0dd1d6db99296fbc71cc1858a6cc1fe5e0009887daace68bb25a1215050406',
    'docs/runbooks/recovery-package-proposal.md': '464aca8e1f654f2b614b60b689f9fb835d0c20f8b07108f3757a7bcf668ad80e',
    'tests/recovery/test_extract_approved_package.py': 'dfe11096b6553a804accbac34e3b02c78cccd9b1540e2d8750d53068ea7c497a',
    'tests/recovery/test_publication_approval.py': '6f46db69ea927f1db488b6afbb0e2b90e6f7047f3200e1637f372ae3f7a1214c',
    'tests/recovery/test_publisher_trust.py': '2d4b92162d5b025457e96ef929a8ed4f598bfde30eeb344f443b1f99870f7e4c',
    'tests/recovery/test_verify_package.py': '211d23915066147f2a99da6c36d75b6bcf3a64ca8583da00c8eab1b09606cb6f',
}


def applies(repository, pr_number, base_ref, head_ref):
    return repository == REPOSITORY and (
        (pr_number == SOURCE_PR and base_ref == SOURCE_BASE_REF and head_ref == SOURCE_HEAD_REF)
        or (pr_number == TOOLING_PR and base_ref == TOOLING_BASE_REF and head_ref == TOOLING_HEAD_REF)
    )


def verify(repository, pr_number, base_ref, base_sha, head_ref, head_sha,
           changed_files, file_digests):
    failures = []
    if not applies(repository, pr_number, base_ref, head_ref):
        failures.append("repository, PR, or branch pair differs from reviewed scope")
    expected_pair = (
        (SOURCE_BASE_SHA, SOURCE_HEAD_SHA) if pr_number == SOURCE_PR
        else (TOOLING_BASE_SHA, TOOLING_HEAD_SHA)
    )
    if (base_sha, head_sha) != expected_pair:
        failures.append("base or head SHA differs from reviewed PR #95/#96")
    if set(changed_files) != set(REVIEWED_FILES) or len(changed_files) != len(REVIEWED_FILES):
        failures.append("changed-file set differs from reviewed recovery assets")
    if file_digests != REVIEWED_FILES:
        failures.append("one or more reviewed recovery asset digests differ")
    return failures
