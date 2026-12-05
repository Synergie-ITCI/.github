# Four-stage release: Saksham pilot

**Status: active for `Synergie-ITCI/saksham` since 5 December 2026.** No other application is switched. Agent and developer instructions: [`release-instructions.md`](release-instructions.md). Policy: "Amendment: One Production Approval" in [`company-branch-release-governance.md`](company-branch-release-governance.md).

This page was written before activation, when the pilot was inactive. The earlier text is in this file's Git history.

## Implemented and activated

- Central engine [`synergie-release.yml`](../.github/workflows/synergie-release.yml), pinned by Saksham's `deploy.yml` at the commit released as `pr-qa-v1-rc545`.
- Saksham selects `pr-qa-v1-rc545` for PR QA. The organisation's required PR-QA workflow for Saksham `main` is pinned to a central commit that resolves the same selection.
- One AWS role and one fixed SSM document per environment; GitHub environments `saksham-staging` (branch `staging`) and `saksham-production` (branch `main`).
- The Executive Release Authority's public key in `policy/executive-override-signers`; the private key is held in the Mac's Secure Enclave and needs Touch ID for each signature.
- The approval app, installed on the Executive Release Authority's Mac.
- Saksham's earlier SSH deploy workflow replaced on `main` and `staging`, and its SSH deploy secrets removed.

## Verified in production

First governed release, 5 December 2026 (Saksham workflow run `47503422438`):

| Item | Result |
|---|---|
| Approval | one signature with Touch ID, accepted by the workflow |
| Released commit | `d671872`, the commit and artifact that ran on staging; previous `40a9b2e` |
| Database backup | taken, stored encrypted off the server, read back and matched, 15-day expiry applied |
| Database migrations | none pending |
| Health | passed; live commit, home page and web service checked again afterwards |
| Approval to verified production | 5 minutes 21 seconds |
| Automatic staging deployment | 50 seconds |
| Refusal | an unsigned authorization was refused before anything changed (run `47502812523`) |

The release changed no application code.

## Verified on the real staging server only

Rehearsal run `47488670811`: unsigned and wrongly signed authorizations refused; temporary OIDC credentials limited to the fixed document and the application's own storage prefix; one additive and one destructive migration run and disclosed; backup bytes matched; a forced health failure rolled the code back and left staging healthy.

## Not yet verified or outstanding

- The pipeline's own merge of `staging` into `main`. For the first release the pull request was merged with the usual access before approval.
- Rollback in production.
- A production release that runs database migrations.
- Executive Override on a production release.
- Restoring the database from a release backup.
- Any application other than Saksham.
- The header comment of `synergie-release.yml` still says "Inactive"; it changes with the next engine change.

## How a release runs

1. Open pull requests as now. Required checks run automatically and report on the pull request.
2. Merge to `staging`. The workflow bundles that commit, stores it under its digest, installs it on staging, runs the migrations, checks health, and prints the application address, the migrations, any destructive or irreversible statements and the approval command for that commit and artifact.
3. Test the application. Open the `staging → main` pull request. To reject, do not approve; fix and merge to `staging` again.
4. Approve for Production: Saurabh opens the approval app, presses the button and touches the fingerprint sensor. The app signs the repository, commit and artifact and starts the release workflow on `main`.
5. The workflow verifies the signature, merges if needed, stores a database backup off the server, installs the same bundle, checks health and restores the previous commit on failure.

## What is specific to Saksham

`tools/adapters/saksham.py` (migrations, their risk, dependency files) and `tools/adapters/saksham.sh` (PHP, MySQL, backup, install, health). The deployment target is a managed server through SSM. Application code on staging runs only through an unprivileged, sandboxed runner named in the SSM document (`--app-runner`); the staging site is served by its own sandboxed web instance.

Health means: the home page answers without PHP or database error text, the application's database connection works, no new PHP fatal or parse errors are logged, and the live commit is the approved one.

A change to `composer.json` or `composer.lock` is refused because installed dependencies are not part of the bundle.

## Access, backup and recovery

- **Cloud access:** GitHub Actions OIDC only. Each role trusts one repository, one environment, one branch and the exact central workflow commit. No stored AWS keys and no SSH.
- **IAM:** a role may send only its own SSM document to the one managed server, read the command result, and read and write only its application's release artifacts and its own environment's backups.
- **SSM:** the document holds a fixed script. The caller chooses only validated parameters; there are no free-form commands.
- **Backup:** every release dumps the database before changing anything, stores it off the server, reads it back and compares its SHA-256. Without a verified backup nothing is installed.
- **Rollback:** if installation or health verification fails, the previous commit is restored and checked. The database is never restored automatically.

## AWS pieces for an application

Each is created only after the owner approves switching that application.

| Piece | Source |
|---|---|
| One role per environment, no stored keys | `iam/synergie-release-saksham-*.template.json` |
| One fixed SSM document per environment | `python3 tools/release_aws.py --adapter saksham ...` (`--help` lists the settings) |
| Artifact and backup prefix | an existing private, encrypted, versioned bucket |
| `<prefix>/db/` expires after 15 days; `<prefix>/held/` keeps override-retained backups under the bucket's default | lifecycle rule |
| Only the release roles and the Executive Release Authority may write or delete under `<prefix>/` | bucket policy statement |
| GitHub environments `saksham-staging` (branch `staging`) and `saksham-production` (branch `main`) | repository settings |

The server receives no AWS credentials: it reads the bundle and writes the backup through short-lived links.

## Activation requirements

Met for Saksham before activation; every further application must meet them again.

1. Staging is a faithful rehearsal of production and cannot write production resources: separate database account, upload prefix and storage key, test (or no) credentials for outside services, and a runtime user that cannot read production settings or write production files.
2. The AWS pieces above exist and the repository variables named in the caller are set.
3. Central PR-QA accepts the replacement deploy workflow.
4. A rehearsal on the real staging server passes through OIDC and SSM, including a forced health failure.
5. The lifecycle rule and bucket policy statement above are in place and verified.
6. The Executive Release Authority's public signing key is registered. Without it no production release is possible.
7. The legacy deploy workflow is replaced and, after the first verified release, its deploy secrets are removed.
8. Any organisation ruleset that requires a PR-QA workflow for the repository is pinned to a commit that resolves the new selection.
9. The approval app is reinstalled when `policy/release-applications.json` changes.

## Limits

- A cancelled runner can stop a deployment between install and verification. Check the live commit after any cancelled run.
- Rollback restores code, not the database. Restoring a backup is a deliberate decision, never automatic.
- The Saksham production backup took about 4 minutes when timed on 5 December 2026. The steps allow about 30 minutes.
- If a deployment fails after the merge, `main` holds a release that is not live.
- The approval app shows no window while the release runs; it reports when the run finishes.

## Measure

First release figures are under "Verified in production". For each pilot release record: first pull request, staging healthy, approval, production verified, approvals requested, refusals and why, rollbacks, and manual steps. The deployment records give the staging, approval and production times. Compare with the previous Saksham release.
