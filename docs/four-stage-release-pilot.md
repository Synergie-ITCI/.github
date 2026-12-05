# Four-stage release: Saksham pilot

Inactive. Merging this change installs nothing in Saksham.

## How a release runs

1. Open pull requests as now. Required checks run automatically and report on the pull request.
2. Merge to `staging`. The workflow bundles that commit, stores it under its digest, installs it on staging, runs the migrations, checks health, and prints the application address, the migrations, any destructive or irreversible statements and the approval command for that commit and artifact.
3. Test the application. Open the `staging → main` pull request. To reject, do not approve; fix and merge to `staging` again.
4. Approve for Production: Saurabh opens the approval app, presses the button and touches the fingerprint sensor.
5. The workflow verifies the signature, merges if needed, stores a database backup off the server, installs the same bundle, checks health and restores the previous commit on failure.

## What is specific to Saksham

`tools/adapters/saksham.py` (migrations, their risk, dependency files) and `tools/adapters/saksham.sh` (PHP, MySQL, backup, install, health). The deployment target is a managed server through SSM. Application code on staging runs only through an unprivileged, sandboxed runner named in the SSM document (`--app-runner`); the staging site is served by its own sandboxed web instance.

Health means: the home page answers without PHP or database error text, the application's database connection works, no new PHP fatal or parse errors are logged, and the live commit is the approved one.

A change to `composer.json` or `composer.lock` is refused because installed dependencies are not part of the bundle.

## AWS pieces, created only after approval

| Piece | Source |
|---|---|
| One role per environment, no stored keys | `iam/synergie-release-saksham-*.template.json` |
| One fixed SSM document per environment | `python3 tools/release_aws.py --adapter saksham ...` (`--help` lists the settings) |
| Artifact and backup prefix | an existing private, encrypted, versioned bucket |
| `<prefix>/db/` expires after 15 days; `<prefix>/held/` keeps override-retained backups under the bucket's default | lifecycle rule |
| Only the release roles and the Executive Release Authority may write or delete under `<prefix>/` | bucket policy statement |
| GitHub environments `saksham-staging` (branch `staging`) and `saksham-production` (branch `main`) | repository settings |

The server receives no AWS credentials: it reads the bundle and writes the backup through short-lived links.

## Before activation

1. Staging is a faithful rehearsal of production and cannot write production resources: separate database account, upload prefix and storage key, test (or no) credentials for outside services, and a runtime user that cannot read production settings or write production files.
2. The AWS pieces above exist and the repository variables named in the caller are set.
3. Central PR-QA accepts the replacement deploy workflow.
4. A rehearsal on the real staging server passes through OIDC and SSM, including a forced health failure.
5. The lifecycle rule and bucket policy statement above are in place and verified.
6. The Executive Release Authority's public signing key is registered. Without it no production release is possible.
7. The legacy deploy workflow, which reaches the server over SSH and runs staging code outside the sandbox, is replaced and its SSH secrets are removed.

## Limits

- A cancelled runner can stop a deployment between install and verification. Check the live commit after any cancelled run.
- Rollback restores code, not the database. Restoring a backup is a deliberate decision, never automatic.
- A production database backup has not been timed. The steps allow about 30 minutes.
- If a deployment fails after the merge, `main` holds a release that is not live.

## Measure

For each pilot release record: first pull request, staging healthy, approval, production verified, approvals requested, refusals and why, rollbacks, and manual steps. The deployment records give the staging, approval and production times. Compare with the previous Saksham release.
