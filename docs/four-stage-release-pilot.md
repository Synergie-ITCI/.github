# Four-stage release: Saksham pilot

Inactive. Merging this change installs nothing in Saksham.

## How a release runs

1. Open pull requests as now. PR-QA and security checks run automatically.
2. Merge to `staging`. The workflow deploys that commit, runs additive migrations, checks health, and prints `release = <commit>:<digest>` with the migrations it carries.
3. Test staging. Open the `staging → main` pull request.
4. Approve for Production: run **Deploy Saksham** from `main` with the printed value (own pull requests), or approve and merge the pull request (a developer's).
5. The workflow verifies the approval, merges if needed, backs up the database, deploys, checks health and restores the previous commit on failure.

Health means: the home page answers without PHP or database error text, the application's database connection works, no new PHP fatal or parse errors are logged, and the live commit is the approved one.

The artifact is the commit itself; there is no build step. A change to `composer.json` or `composer.lock` is refused because installed dependencies are not part of it.

## Before activation

1. Staging is a faithful and separate rehearsal of production, including its database.
2. The hosts, the runner and the workflow token meet what the tooling needs.
3. The repository variables named in the caller are set, with verified host keys.
4. Central PR-QA accepts the replacement deploy workflow.
5. A staging rehearsal passes, including a forced health failure.
6. Backup location meets the recoverability standard.

The detailed readiness findings are held privately, not in this public repository.

## Limits

- A cancelled runner can stop a deployment between install and verification. Check the live commit after any cancelled run.

## Measure

For each pilot release record: first pull request, staging healthy, approval, production verified, approvals requested, refusals and why, rollbacks, and manual steps. The deployment records give the staging, approval and production times. Compare with the previous Saksham release.
