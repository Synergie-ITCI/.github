# Synergie Branch and Release Governance

## Permanent Model

Synergie repositories use four simple gates:

### Gate A — Code / CI

Normal engineering work moves through:

`feature → development`

Developers may create, test, review, and merge normal feature work without Saurabh involvement, subject to repository CI and branch rules.

Permanent automated controls include:

- Architecture Governance
- Pull Request Quality Assurance
- security and secret checks
- migration safety
- repository integrity
- technical risk detection
- QA/risk/delta evidence

### Gate B — Staging

Validated development moves through:

`development → staging`

This is a developer/self-service engineering promotion.

Saurabh approval is not required merely to place validated work on staging.

Staging must remain representative of the release candidate and must use controlled deployment with health verification.

### Gate C — Release QA to Main

Promotion from:

`staging → main`

requires explicit Saurabh release QA/authorization.

The authorization is for the exact release being promoted.

Saurabh may authorize a release he authored; GitHub native self-review limitations must not create a governance deadlock.

The central Review Policy check applies this owner exception and the developer
approval requirement to every PR targeting `main`, including a separately
governed direct-to-main correction. This does not authorize a noncanonical
promotion or relax its other checks.

Main represents the approved release baseline.

### Gate D — Production

Production is separate from Gate C.

Moving code to `main` MUST NOT automatically deploy production.

Production deployment requires a separate explicit Saurabh approval.

The deployment must use the exact approved SHA/artifact and preserve a verified rollback/recovery path.

## Amendment: One Production Approval (four-stage release)

Takes effect for an application only when the Executive Release Authority has approved this amendment and a merged, owner-approved change switches that application's release workflow to it. Until then Gate C and Gate D above remain separate and unchanged. Saksham is the first pilot.

The stages are: develop with automatic CI (Gate A); staging and acceptance (Gate B, with Saurabh accepting the working application); Approve for Production; automatic production deployment.

### The approval

Saurabh is the sole Executive Release Authority. One explicit "Approve for Production" decision by Saurabh is both the Gate C and the Gate D authorization and records acceptance of staging. No separate Gate C or Gate D request is made.

- For Saurabh's own pull requests it is Saurabh's run of the release workflow naming the exact commit and artifact. Authorship never disqualifies it, and no independent human approval is required.
- For a developer's pull request it is Saurabh's approving review of the exact `staging → main` head, after which merging it starts the deployment. Saurabh may use the release workflow instead once the required checks pass.

It is bound to one tested commit and artifact, is valid only if given after healthy staging, works once, and expires after 24 hours. A failed or rolled-back deployment consumes it.

It authorizes the merge to `main`, the deployment of the same artifact that ran on staging, the database migrations described below, and restoration of the previous release if verification fails. It authorizes nothing else. Agents must never give it.

### Database migrations

A migration travels with the approval, with no separate migration authorization, only if all of these hold:

- it was listed with the candidate before approval;
- the same file content ran on staging;
- it only adds things the previous code can ignore (new table, new index, or new optional column), so it can stay in place if code is rolled back;
- a verified database backup is stored off the server before it runs.

Anything else, including any drop, delete, update, rename, type change, data load or statement the check cannot classify, is treated as destructive or irreversible and needs separate authorization under `audited-migration-authorization.md`. The automatic path refuses it.

Rollback restores code only. It does not restore the database automatically.

### Unchanged

Required checks, recovery requirements, execution receipts where they apply, and every rule for applications that have not been switched.

### Execution

GitHub Actions obtains temporary AWS credentials through OIDC, for a role bound to the repository, branch, environment and exact central workflow commit. It runs only a fixed SSM document on the intended server. No stored AWS keys and no SSH. Another approved mechanism may be used only where SSM is genuinely unavailable.

The artifact is built once, when the commit is deployed to staging, and stored under its digest. Production installs those same bytes. The database backup is stored off the server, then read back and its SHA-256 compared with the dump, before anything changes.

## Permanent Principles

- The canonical promotion path is `feature → development → staging → main`; direct feature-to-staging, feature-to-main, and development-to-main promotions are rejected unless a separately documented governed exception applies.
- One logical repository-scoped objective uses one task branch and one pull request by default. Keep the PR open until the complete objective is satisfied, including related implementation, tests, fixtures, documentation, workflow references, review fixes, and PR-QA corrections.
- Before merge, inspect downstream callers, releases, migrations, rollback, and cross-repository dependencies. Revalidate readiness against the PR's current HEAD; earlier PASS results are valid only when relevant inputs have not changed.
- Rebase or update only the task branch when necessary. Never rewrite protected or shared branches. If task-branch history must be repaired and governance permits it, use `--force-with-lease`; never use plain `--force`.
- Separate repositories require separate PRs. Before opening another sequential PR for the same repository-scoped objective, state why the open PR cannot be reused, the exact technical or governance reason, whether separation is unavoidable, and the expected remaining PR count.
- Separate PRs are allowed only when immutable post-merge metadata must exist first, work belongs to another repository, an independently reviewable or deployable stage materially reduces risk, a newly discovered foundational or higher-risk defect requires different scrutiny/validation/rollback, an urgent security or hotfix must remain isolated, governance technically requires separation, or the user explicitly authorizes it.
- Never combine unrelated work or force a higher-risk change into an oversized PR merely to reduce PR count.
- If a corrective PR was reasonably discoverable before merge and no exception applies, record an `avoidable PR-fragmentation event` with the missed check and preventive improvement. Do not assign blame, and do not apply this to legitimate exceptions.
- Complete known implementation, tests, documentation, and release-reference updates before merging. Prove a release candidate before tagging or activation. A separate activation PR is allowed only when immutable tag or ruleset metadata cannot exist beforehand; earlier immutable releases must be preserved.
- Multiple ordinary linear commits are allowed. Repository Hygiene blocks accidental merge commits and other unproven lineage, not commit count.
- Promotions must preserve the destination's governed ancestry. Use direct canonical promotion when ancestry is already valid, or the existing bounded tree-neutral alignment procedure; do not casually merge long-lived destination branches backward.
- No routine governance bootstrap process.
- No enrollment/provenance/candidate-ID machinery.
- No one-time deployment-risk authorization registry.
- No generic administrator bypass as the normal release path.
- Automated technical QA remains mandatory where configured.
- Saurabh approval is required only at Gate C and Gate D.
- Production deployment is never implied by merge to main.
- Recovery capability is mandatory for production.
- Merging `development` to `staging` may hand off to a separately configured governed UAT deployment. Merging `staging` to `main` is Gate C promotion only; production remains a separately approved Gate D exact-SHA deployment.
- Each pull-request boundary has one canonical PR-QA caller. A generic caller must exclude a boundary once an approved staging or production wrapper owns that boundary, preventing duplicate or conflicting checks.
- Historical Governance V2 records may remain archived for audit history only; they are not active policy.

## Required Status Checks

The canonical permanent status checks are:

- `Architecture Governance`
- `Pull Request Quality Assurance / Pull Request Quality Assurance`

Repository-specific callers may render the PR-QA job context according to the caller workflow name; repository rulesets must require the exact context actually emitted by that repository.

## Pilot Validation

This model was live-proven using:

- Programme Management Platform
- Telemedicine Backend

Both pilots validated controlled CI, staging promotion, release governance, and secure AWS deployment without retaining Governance V2 machinery.
