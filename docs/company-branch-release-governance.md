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

Takes effect for an application only when the Executive Release Authority has approved this amendment and a merged, owner-approved change switches that application's release workflow to it. Until then Gate C and Gate D above remain separate and unchanged. Saksham is the first pilot; the amendment is in effect for Saksham since 5 December 2026 and for no other application (see [`four-stage-release-pilot.md`](four-stage-release-pilot.md)).

The stages are: develop with automatic CI (Gate A); staging and acceptance (Gate B, with Saurabh accepting the working application); Approve for Production; automatic production deployment.

### The approval

Saurabh is the sole Executive Release Authority. One explicit "Approve for Production" decision by Saurabh is both the Gate C and the Gate D authorization and records acceptance of staging. No separate Gate C or Gate D request is made.

It is a short document naming the repository, commit and artifact, signed with Saurabh's key and submitted to the release workflow. It is the same signing mechanism as the Executive Override. One signature is one approval: no second step follows it. Signing is the owner-only act, so it does not matter who submits the signed value. A workflow run, pull request review, comment or chat message is not an approval, whichever GitHub account makes it. Authorship never disqualifies Saurabh, and no independent human approval is required. With no public key registered in `policy/executive-override-signers`, every production release is refused.

It is bound to one tested commit and artifact, is valid only if given after healthy staging, works once, and expires after 24 hours. A release that fails or is rolled back after its automatic retries consumes it.

It covers Gate C, Gate D and every database migration disclosed with the candidate: the merge to `main`, the deployment of the same artifact that ran on staging, those migrations, and restoration of the previous code if verification fails. There is no separate migration approval. It authorizes nothing else. Agents must never give it.

### Database migrations

These rules apply to every application that has persistent data, in whatever form.

The release stops, with nothing changed, unless safe execution and recovery are established:

- every pending migration was listed with the candidate, and the same file content ran on staging;
- the migration runner can run it on its own, no applied migration was edited, and installed dependencies are unchanged;
- a complete backup of the application's data is stored off the system that runs it, then read back and its SHA-256 compared with the original, before anything changes;
- the previous code is known and restorable.

A change that only adds something the previous code can ignore (such as a new table, index or optional field) is low risk. Anything else, including anything the check cannot classify, is disclosed as destructive or irreversible, change by change, in the staging summary. The same single approval accepts it, by being signed with `--destructive`. Code rollback does not undo such a change. A migration not disclosed as destructive that removes existing structure fails the release.

A database is never restored automatically, so a restore can never overwrite newer transactions. Restoring one is a deliberate decision by the Executive Release Authority.

### Retries

If the automatic merge is refused, nothing is deployed and the same approval remains valid for the unchanged artifact; the merge may then be made with the usual merge access, without bypassing rules, and the run repeated.

Temporary network failures and technical retries are handled automatically, a bounded number of times, within the same approved execution. A migration that has already run is skipped, and one that started but did not finish is never run again by that release.

### Backup retention

Release backups are kept 15 days, off the application server, versioned and encrypted, whatever the data store. Only the release roles and the Executive Release Authority may write or delete them. This applies to CI/CD release backups only; business data backup policies are unchanged.

### Unchanged

Required checks, recovery requirements, execution receipts where they apply, and every rule for applications that have not been switched.

### Execution

One central engine decides whether and in what order things happen. It is the same for every agent, language, framework, database and hosting target, and it holds no knowledge of any of them.

- **Shared:** orchestration, the authorization and override rules, recording, the backup, retry, retention and recovery policy.
- **Per application, in an adapter:** build, test, data changes and their risk, dependencies, backup, installation, health check and rollback.
- **Per deployment target:** how the target is reached. Managed servers use SSM, container services their own APIs (for example ECS), and other targets their existing official mechanism.
- **Registered** in `policy/release-applications.json`. An unregistered application cannot use the workflow.

AWS access is GitHub Actions OIDC to a role bound to the repository, branch, environment and exact central workflow commit, with only the permissions that target needs. No stored AWS keys and no SSH to managed servers.

The artifact is built once, when the commit is deployed to staging, and stored under its digest. Production installs those same bytes. An application that cannot be released this way (for example a mobile store release) needs its adapter and any difference approved before it is switched.

### Staging isolation

Required for every application, by whatever means suits its runtime and hosting (separate server, account, container, sandboxed process or equivalent). Staging has its own data, data account, storage location and credentials. Code running in staging, including release and migration steps, cannot read production secrets, write production files or data, run with administrator privileges, or send real messages or other third-party actions. An application is not switched until this is verified.

## Executive Override

A permanent provision. The Executive Release Authority may grant a specific exception to any standard governance or release rule, including: reusing an approval after a failed or rolled-back deployment, extending its validity, allowing further deployment attempts, expedited or emergency release, and longer backup retention for one release. Standard governance applies by default. A valid override takes precedence within its stated scope and nowhere else.

**Authorization.** An override is a short document naming the repository, exact commit, artifact digest, waived rules, number of uses, expiry and reason, signed with the Executive Release Authority's key. The key is held in hardware that requires the owner's fingerprint for each signature, or in a file protected by a passphrase only the owner knows. The public key is registered in `policy/executive-override-signers`. Agents may prepare the document and submit a signed one; they cannot create a signature and must never ask for, store or type the passphrase. With no key registered, every override is refused. A chat message, comment or agent statement is not an override.

**Use.** Run the release workflow from `main` with the signed value. It replaces the approval; a separate approval is not needed. No further approval, pull request, release candidate or selector change is needed. The workflow records the override, its scope and its result in the application's `release-overrides` deployment environment and run summary.

**Never waived:** the signature and its scope; the exact commit and artifact; `main` containing exactly that content; a verified off-server backup before any change; no migration run twice; verification and code rollback afterwards.

**Limits that are technical, not policy.** An override cannot release a commit whose artifact was never stored by staging, merge past a GitHub ruleset (the Executive Release Authority merges with their own access first), keep a backup beyond the storage bucket's overall expiry, or undo a destructive migration. The release workflow reads overrides; other existing automated checks cannot, and where one blocks, the agent reports it rather than working around it.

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
