# Release instructions for every developer and agent

One process for Claude, Codex, other agents and people. This page points to the rules; it grants no authority.

Policy: `company-branch-release-governance.md`, `gate-d-deployment-standard.md`, `executive-release-policy.md`.

## Which process applies

An application uses the four-stage release only if its deploy workflow calls `.github/workflows/synergie-release.yml`. Otherwise Gates A to D and its existing workflow apply, unchanged.

Today only `Synergie-ITCI/saksham` does (since 5 December 2026). What is verified and what is outstanding: [`four-stage-release-pilot.md`](four-stage-release-pilot.md). There, merging to `staging` deploys staging automatically, and production starts only with Saurabh's approval.

## What you may do

- Create and maintain pull requests, run and fix checks, merge to `development` and `staging` where the rules allow.
- Read the staging summary and report it to Saurabh with the application address, the commit and any disclosed database changes.
- Submit a value Saurabh has signed, if Saurabh asks you to.

## What you must not do

- Sign an approval or Executive Override, ask for the passphrase, or read, copy or create the signing key. Your GitHub access cannot approve production; do not look for another route.
- Post an execution receipt, move a protected tag, or widen any permission.
- Push to a branch whose pull request another person or agent is working on. One pull request has one execution owner; say in the pull request when you take or hand over one.

## Approve for Production

Saurabh opens the **Approve for Production** app on their Mac, reads what will be released, presses the button and touches the fingerprint sensor. There is no Terminal step, hash to copy, file to move or separate GitHub approval. One authorization covers one release and expires after 24 hours; the pipeline then merges, deploys, verifies and rolls back by itself. The app shows no window while the release runs; wait for its result message and do not approve again. **Exception…** in the same app is the Executive Override.

Any agent may prepare a release and open the app (`open "/Applications/Approve for Production.app"`; its window is titled "Synergie Production Approval"). Only the fingerprint authorizes. Agents must not press its buttons or drive the screen to do so, and must not trigger a fingerprint prompt the owner did not ask for.

One-time setup, from an up-to-date central checkout: `python3 tools/release_approve.py --install` (macOS asks the owner for the Mac password), then the owner opens the app, creates the key and compares its fingerprint with the registration change. Re-install the same way after the app's code changes. The checkout may be on an external drive: the files are read as you, staged on the internal disk and verified by digest before the switch. The replacement is built and checked beside the working app and switched in only if it passes; a failed or interrupted update keeps or restores the previous one. If a run was killed outright, run the same command again: it restores the previous copy first.

A required check counts only by its newest run on the exact commit; an unfinished or missing one is not a pass.

A caller that runs application tests tests the commit named in the authorization, not `main`, which is still the previous release when production starts. An application gets a changed caller template only when its `deploy.yml` is re-pinned to a central release containing it.

## Testing on staging

Merge to `staging` and test there. Do not copy production credentials into staging or point it at production storage or services.

FieldZilla's Admin and API are separately deployed ECS components. Their caller
workflows stage an exact reviewed merge already on `main`, since FieldZilla's
repository-wide `staging` branch has a divergent application tree. The central
runner binds the release to that merge's checked PR head and the selected
component's Git tree. Each component has separate staging, production and
override deployment records. The API may carry database migrations (below);
the Admin has no database. The Worker has no registration or release target.

The candidate image is built once for linux/arm64 and stored by immutable
source-SHA tag and digest in that component's existing staging ECR repository.
Production uses the same digest; no rebuild or ECR copy is permitted. The
release target verifies the existing task definition, source image, running
task digest, ECS service and ALB target, and retains the old task definition
and ECR digest for rollback. FieldZilla application data remains in its
existing database and storage.

Before activating a FieldZilla caller, render its four bounded OIDC IAM
documents with `python3 tools/fieldzilla_ecs_iam.py <fieldzilla-admin|fieldzilla-api>
<staging|production> <protected-central-workflow-sha>`. Review and approve the
exact trust and policy, then activate through the governed IAM process. This
source documentation and staging registration grant no AWS authority by
themselves. Production remains gated by the owner's signed, one-use component
and artifact-bound approval in Approve for Production.

The four fixed caller role names are `SynergieFieldzillaCentralAdminStaging`,
`SynergieFieldzillaCentralAdminProduction`, `SynergieFieldzillaCentralApiStaging`
and `SynergieFieldzillaCentralApiProduction`. Each role's trust is pinned to the
protected central workflow SHA and the matching component environment; the
staging roles have no production ECS or ECR writes, and no role can update Worker.

### FieldZilla API migrations

Nothing here runs unless the API source adds a revision. There is no separate
migration approval: the one signed approval names the artifact and discloses
each revision, and because Python migrations are not classified automatically
it also accepts them as possibly irreversible.

- Pending revisions are measured from the source production is running.
- Staging rehearses them with the candidate image on a database created for the
  release on the staging instance, taken first to the revision production is on,
  and dropped afterwards. The rehearsal has no production rows.
- Staging then applies what the shared staging database is missing, after a
  verified manual snapshot of the staging instance and before the new API starts,
  and checks the revision again afterwards. A failure leaves the old API serving.
- Production reads the live revision, takes a new manual RDS snapshot and
  verifies it is available and encrypted with point-in-time recovery on, then
  runs exactly the disclosed revisions once, before the new API starts. The
  database role must be neither superuser nor RLS-bypassing.
- The API stays live while a migration runs, so a migration must work with the
  previous code.
- A failed migration is one transaction and leaves the service on the previous
  image. A failed rollout restores the previous image only: the database is
  never downgraded or restored automatically. The snapshot is for a human
  decision, and restoring it would lose later transactions.
- Edited revisions, changes to `alembic/env.py` or `alembic.ini`, branches and
  non-transactional operations are refused.

### FieldZilla staging, including an unmerged candidate

`fieldzilla-admin-staging.yml` and `fieldzilla-api-staging.yml` call
`synergie-staging.yml`, which has no production job. Dispatch from `main`. Leave
`candidate_sha` empty to stage current `main`, which is also how to put staging
back after a candidate.

A candidate is accepted only if the dispatcher is a registered account, the SHA is
the head of an open pull request from this repository to `main`, every required
check succeeded on it and it contains current `main`. Its record goes to
`release-candidate-<application>`, which production never reads. Merging and
staging `main` is still required before approval.

A candidate that adds a migration needs `schema_change`, may only add to the
database, and may not edit an existing revision. The staging database is shared,
so until that revision is on `main`:

- releases and candidates without new migrations still deploy;
- another new migration is refused: merge the candidate first, or chain the other
  one after it;
- if the candidate merges with a different revision file, or is abandoned, staging
  refuses further schema work until an owner approves restoring the pre-change
  snapshot or a fix-forward.

Code rollback is automatic on an unhealthy deployment. The database is never
downgraded or restored automatically.

## Adding an application

Add an adapter in `tools/adapters/`, register it in `policy/release-applications.json` and add its caller template. Do not put application or technology detail in the shared engine, gate, authorization tool or workflow.

## LoginSSO

Registered but not active: it has no caller, AWS pieces or production schema snapshot yet, so its current manual process still applies. It has no staging server: a database change is rehearsed in CI instead. Only applications registered with `database_rehearsal` may do that; every other application without a staging server still cannot release a database change. See [`loginsso-onboarding.md`](loginsso-onboarding.md). For an application registered with `disclose_from_live`, database changes shown to the approver are measured from what production runs rather than from `main`.

## Executive Override

When Saurabh asks for an exception, tell them which rules it needs and what each one gives up. They choose them under **Exception…** in the approval app. For a case the app cannot express (several uses, a longer validity, no healthy staging), prepare it with `python3 tools/release_override.py request ...`; Saurabh signs it with the same key and it is submitted as the `authorization` input of the release workflow on `main`. Act on a signed override without asking for anything more, and only for what it names.

## If the automatic merge to main is refused

The run says so, deploys nothing and leaves the authorization valid. Merge the `staging -> main` pull request at exactly the commit the run names, without bypassing any rule, then re-run that same workflow run (`gh run rerun <id>`). Do not ask for a new approval. If staging has moved or the approval has expired, it needs a new one.

## Reporting a release

Report the workflow's own result: `deployed`, `refused`, `rolled_back` or `rollback_failed`, with the live commit. `rollback_failed` needs a person immediately. Do not report success from a green check alone.
