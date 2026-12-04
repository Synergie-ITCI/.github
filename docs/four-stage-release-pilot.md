# Four-stage release: Saksham pilot

Inactive. Merging this change installs nothing in Saksham.

## How a release runs

1. Open pull requests as now. Required checks run automatically and report on the pull request.
2. Merge to `staging`. The workflow bundles that commit, stores it under its digest, installs it on staging, runs additive migrations, checks health, and prints the application address, the migrations and `release = <commit>:<digest>`.
3. Test the application. Open the `staging → main` pull request. To reject, do not approve; fix and merge to `staging` again.
4. Approve for Production: run the deploy workflow from `main` with the printed value (own pull requests), or approve and merge the pull request (a developer's).
5. The workflow verifies the approval, merges if needed, stores a database backup off the server, installs the same bundle, checks health and restores the previous commit on failure.

Health means: the home page answers without PHP or database error text, the application's database connection works, no new PHP fatal or parse errors are logged, and the live commit is the approved one.

A change to `composer.json` or `composer.lock` is refused because installed dependencies are not part of the bundle.

## AWS pieces, created only after approval

| Piece | Source |
|---|---|
| One role per environment, no stored keys | `iam/synergie-release-saksham-*.template.json` |
| One fixed SSM document per environment | `python3 tools/release_aws.py --help` |
| Artifact and backup prefix | an existing private, encrypted, versioned bucket |
| GitHub environments `saksham-staging` (branch `staging`) and `saksham-production` (branch `main`) | repository settings |

The server receives no AWS credentials: it reads the bundle and writes the backup through short-lived links.

## Before activation

1. Staging is a faithful rehearsal of production and does not share its writable data.
2. The AWS pieces above exist and the repository variables named in the caller are set.
3. Central PR-QA accepts the replacement deploy workflow.
4. A rehearsal on the real staging server passes through OIDC and SSM, including a forced health failure.
5. The backup retention period of the chosen bucket meets the recoverability standard.

## Limits

- A cancelled runner can stop a deployment between install and verification. Check the live commit after any cancelled run.
- Rollback restores code, not the database. Restoring a backup is a deliberate, separately authorized action.
- If a deployment fails after the merge, `main` holds a release that is not live.

## Measure

For each pilot release record: first pull request, staging healthy, approval, production verified, approvals requested, refusals and why, rollbacks, and manual steps. The deployment records give the staging, approval and production times. Compare with the previous Saksham release.
