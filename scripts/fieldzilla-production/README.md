# FieldZilla application execution preparation

DRAFT — not activated, not a completed AWS rehearsal, not a Gate D package.

This is the next separately reviewed execution increment, not part of application
PR712/c92's import authorization. Keep that source/base frozen. The renderer is
an evolution of deploy/production/application_plan.py from the reviewed app;
its production target remains regression-tested. The original app scaffold is
historical preparation; do not copy new central execution code back into712.
The isolated scope has separate names, identities, secrets, targets and logs;
only exact production-registry candidate image digests are reused.

Implemented foundation: strict renderer, exact-manifest owner-comment predicate,
zero-writer and exact image/identity preflight, task/service0 preparation, bounded
migration task polling, private metadata-only before/after database attestation, one-use approval receipts,
exact running image/host/port/healthy-target readback,
exclusive private execution journal, explicit expired-approval refusal, and a
stop-writers recovery that never restores/downgrades the database. AWS retries
are disabled; ambiguous outcomes require inspection. Source-only fake-AWS tests
are not runtime evidence. No AWS mutation or secret-value retrieval has occurred.

For new execution journals, `application_recovery.py --manifest <exact-manifest>
--journal <private-journal>` gives a read-only interruption assessment. The
journal start record binds to the manifest SHA-256, and each task launch records
its phase before the AWS call. The assessment always forbids automatic retry;
an uncertain migration still requires live ECS and database reconciliation and
a separately reviewed recovery. Keep the private journal restricted to the
execution owner. Older journals without manifest binding require manual review.
When selected by a caller, the immutable application workflow runs this
assessment after execution and uploads its metadata-only result beside the
private journal. A missing journal is reported as pre-execution; an empty or
inconsistent journal fails the assessment. The exact manifest stays on the
ephemeral runner and is not added to the execution evidence artifact.

Use the existing application-caller / central-reusable-workflow OIDC model.
Both deployment and hosting must share fieldzilla-production-hosting concurrency
(cancel-in-progress false) in the caller repository. A direct central dispatch
would lack read access to the private application repo; do not transport the
owner's OAuth token or add a broad cross-repo credential as a workaround.

The reusable `fieldzilla-production-application.yml` and `application_runner.py`
now wire the isolated infrastructure increment. The workflow has no push,
pull-request or direct-dispatch trigger. It accepts only a main-only application
caller, verifies the actual reusable-workflow OIDC identity and immutable release
provenance, then verifies the exact manifest artifact and unused owner approval
before assuming the separate rehearsal role. The runner rechecks current source,
base and exact-head checks before each authorized mutation. It registers digest-
pinned definitions, migrates, starts services and verifies executing images and
healthy targets. Production execution is deliberately rejected by this entry
point until its separate promotion/cutover integration is complete.
Unlike the old review renderer, the prepared request disables automatic ECS
image rollback. A schema migration or accepted write can make the previous image
incompatible; an unhealthy deployment must retain data and use reviewed recovery.

This is an infrastructure increment, not a complete application rehearsal. Its
report explicitly sets `rehearsal_passed=false`. Normal authenticated API/Admin,
evidence and original-client-ID reconciliation, and recovery preserving accepted
writes still need a prepared isolated fixture and actual runtime evidence. An
image-only production publisher, scoped identities/resource preparation, protected
main caller, and immutable publication remain prerequisites. Nothing here has
been dispatched, granted, published or deployed.

The default rehearsal uses an authorized isolated AWS target and synthetic data,
never staging or Docker as a substitute. For this FieldZilla release only, the
owner may instead authorize closed-access acceptance on the already provisioned
production target during a maintenance window. That exception must name the
exact candidate, published image digests, production snapshot, migration identity,
writer fence, acceptance evidence and recovery procedure. Public production
routing must remain a fixed 503 while the migration and authenticated acceptance
run. Acceptance must prove tenant isolation, historical-data access, attachments,
duplicate-safe sync, existing 1.0.7 pending-work continuity and recovery that
preserves a write accepted after migration. The separate Gate C promotion,
one-use production execution approval and Gate D cutover approval still apply.
The exception is not granted by this documentation or by a maintenance notice;
the owner must approve its exact production-data risk before execution. No
staging identity, service, database, secret or route may be changed.

Existing production roles Application and TaskExecution are confirmed;
AdminExecution and MigrationExecution returned NoSuchEntity. Reuse the existing
API role rather than proposing duplicate grants.

## Existing three-service production rollout

The production rollout manifest binds the prior API, Admin and Worker task
revisions and the Worker's executing image digest. Before consuming its one-use
approval, the executor verifies that these are the only three running tasks on
the approved host, with no pending cluster task. After approval it registers
a PR #893 one-off task from the prior immutable no-port Worker definition
to read only
tenant-scoped aggregate outbox counts. Nonempty due or processing work aborts
before any service changes, and the probe must leave the cluster. The executor
then registers candidate definitions, stops API and Admin, and waits for their
tasks to exit. A digest-pinned API one-off task rechecks aggregate counts under
the same runtime role and tenant context as Worker. Worker
is stopped only if no processing or due work remains. A second queue attestation
after Worker stops requires zero processing claims; the cluster must then have
zero tasks before migration. The worker is restored using its unchanged task
revision after API and Admin target health is verified; its task, digest and
stable service rollout are read back before infrastructure success is reported.

The transactional outbox is durable, but an interrupted SES send could duplicate
an email on lease retry. The executor therefore never assumes a stop is safe
merely because the ECS task exited. It never clears, requeues or edits outbox
rows. A failed queue proof, writer fence, migration or restoration stops without
automatic replay, database rollback or old-image restart. Keep writers stopped
and reconcile the private journal, task state, database revision and queue
effects before a separately reviewed recovery. This is a maintenance-window
rollout, not zero downtime.

Bootstrap dependency: current main has only hosting and a NO_DEPLOY gate caller.
The small new manual application caller needs its own exact preparation merge;
it must never target staging or gain automatic push deployment. Such a main
change also changes712's base: prepare the final rebind after that reference is
known, and do not stretch the currently issued c92/c8 authorization to it.
Do not silently merge application code before Gate C. The isolated rehearsal
normally precedes Gate C; the separately approved closed-access production
acceptance follows Gate C and must pass before Gate D.

Cutover remains in the existing hosting/IaC approval lane, scoped to production
host routing only. Do not add listener-writing permission to this executor.
API/Admin health is necessary but insufficient: final writes, old-client queued
work, accepted-write-preserving recovery and the one-writer switch require their
own live proof and exact Gate D authorization. APK publication is separate.

The read-only rehearsal context checks main-only manual caller, current main/base
and PR head, central annotated tag/source, and latest exact-head GitHub Actions
checks. The workflow additionally invokes the existing central release verifier;
a matching tag reference alone is insufficient.

`application_iam.py` renders a review-only permission document. It never creates
roles or applies IAM. ECS task discovery includes the exact approved container
instance in the request and policy, with the exact cluster condition. Its supported
resource mapping follows the [AWS ECS authorization reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_ecs.html).
IAM logic simulations on synthetic identities do not prove live execution
permission; no grant is applied. Migration log reads are restricted
to candidate-source streams; PassRole is restricted to four reviewed ECS task
identities. Registration is restricted to three target families and candidate
tags. Secrets, IAM mutation and listener changes are excluded.

Validation: `python3 -m unittest discover -s tests -p 'test_production_*.py'`.
The focused deterministic checks and Ruff cover the prepared source only. They cannot
replace governed exact-head QA, an actual AWS rehearsal or authenticated acceptance.

Execution manifests bind `review_authorizations.baseline` to an issued UUID.
Production rollout manifests also bind `review_authorizations.sql` to an issued
UUID. An image-only request may set `sql` to null only when a fresh, bounded
GitHub PR changed-file read shows no SQL file or Alembic path changed; malformed,
missing, or oversized evidence fails closed. The exact PR #772 production
rollout may also omit SQL review only for its pinned source/base, the reviewed
`0073` to `0074` database transition, and the byte-verified PR #743 migration;
all other production rollouts still require an issued SQL UUID. Before each mutation,
`issued_windows.py` checks their exact source/base/PR bindings, enabled state,
and complete execution window against both live central policy and the activated
immutable QA policy release that actually passed for this candidate. An old green QA result cannot extend an expired decision;
main-only issuance cannot activate a new or extended record. No policy record,
expiry, scanner or consumer selection is changed by this guard.

The exact PR #780 activation hotfix and PR #783 mobile release readback fix may
omit SQL review only for their pinned source/base and unchanged production
revisions `0041+0074` before and after.
The same changed-file proof rejects any SQL or Alembic change. After the normal
three-service writer and queue fence, the executor attests database identity,
role, privilege and revisions twice without launching a migration. It then
starts API and Admin and restores the unchanged Worker. This path does not
retroactively authorize a retry of PR #772's consumed rollout approval.

The exact PR #772, PR #780, and PR #783 SQL-free rollouts may use their ordinary PASS QA reports with
no requested or granted baseline relaxation. The executor still verifies the
selected immutable QA release, exact source/base, live review window, migration
bytes, and production preflight before any mutation. Other production rollouts
retain the baseline authorization requirement.

The exact PR #786 scoped-role promotion may use an ordinary PASS QA report only
with its pinned source/base, centrally reviewed migration 0075 SQL record,
and the `0041+0074` to `0041+0075` database transition. The normal three-service
writer and queue fence, migration attestation, Worker restoration, and one-use
owner approval still apply. This does not create Nidaan roles or assign users.


Executor code and review data use separate immutable references. A main-only
caller can retain its reviewed executor pin while a newly issued review package
passes the normal publication and consumer-activation gates. Main-only issuance
is never sufficient. The manifest must include `qa_evidence` with exactly
`policy_release`, `policy_sha`, `run_id`, `artifact_id`, and `archive_sha256`.
These identify the latest successful required QA check and its final
`pr-qa-results` artifact, not the Phase 1 artifact. The runner verifies the
existing central release resolver's selection, tag protection and provenance,
the detector job's executing release, final artifact digest and job attempt,
and exact PR/head/base report binding before reading the two policy files at
that immutable source. Unknown review schemas fail closed against the executor's
known schemas. Live revocation, changed selection, expired review, stale checks,
or mismatched artifacts stop execution before approval consumption or AWS mutation.
Raw detector logs remain in memory; only the exact release identity is parsed.
If the per-job log read fails, the fallback reads only the QA run's exact
attempt archive, so a rerun cannot substitute an earlier attempt's detector log.
This correction is source preparation, not activation or AWS rehearsal evidence.

## Image publication increment (prepared, not active)

`fieldzilla-production-images.yml` is reusable-only. Its two jobs keep candidate
Docker builds away from the AWS publication identity. `image_runner.py prepare`
packages the exact bounded metadata after current candidate/check/policy checks;
it neither assumes AWS nor consumes execution approval. The same runner validates,
builds, loads and publishes using a same-run digest-checked artifact. ECR readback
must match both manifest and built config digests before publication is acknowledged.
Partial or ambiguous pushes stop without retry.

For image publication, the exact source PR may still be open at the caller base,
or it may be merged with its merge commit reachable from the current protected
main caller. The PR head/base, latest checks, QA run and artifact remain bound
to the reviewed source. Ordinary SQL-free QA is accepted only when its final
report is PASS, names that exact head/base and reports no baseline request or
relaxed checks. Rehearsal and production rollout keep their original gates.

`publisher_policy()` and `publisher_trust()` render review-only JSON; they never
apply IAM. Uploads are restricted to the existing production API/Admin repositories.
Registry-token access is region restricted because that action has no repository
resource scope. Trust requires the immutable repository/owner IDs, main ref and
existing production environment and exact immutable reusable-workflow tag.
The final trust cannot be issued until that tag is separately approved and
verified; the current tag does not contain the new publisher. AWS Access Analyzer found no permission-policy
findings. After adding main/ID/environment trust constraints, its only remaining
trust suggestion was confirmation that audience is single-valued; StringEquals is
already used without a set qualifier. No IAM role has been created.

The live main caller still needs an approved immutable publisher reference and
metadata/publish modes. No published central release contains this new workflow.
Do not point a caller at a nonexistent workflow in rc234 or substitute direct
local push. Finish the executable batch before requesting its protected merge and
any necessary immutable publication; do not churn QA selections or RCs in advance.

Live discovery found only fieldzilla (retained staging) and fieldzilla-production;
there is no separate rehearsal cluster. Production has one host and no services
or tasks. It is production-managed infrastructure, not an implicitly approved
isolated target. Do not borrow staging or treat unused production capacity as
rehearsal authorization. A scoped target/resource/cost approval is still required.
No registry publication, isolated AWS rehearsal or production deployment has run.

## Production execution increment

The production-only execution kind in `fieldzilla-production-application.yml`
requires a separate `rollout` manifest and unused exact owner approval. Before
assuming `SynergieFieldzillaProductionApplicationDeploy`, it verifies the
current main caller, protected immutable executor source and merged exact
application candidate. The runner rechecks the candidate's governed exact-head
QA and active review records before each mutation. The existing engine verifies
the named encrypted manual production snapshot, empty production writer set,
target identities and candidate ECR digests before consuming approval. It then
registers digest-pinned definitions, runs only the scoped migration family,
starts API/Admin and checks target health. It cannot change listeners, DNS,
staging, IAM or a database outside the task's reviewed secret. A successful run
reports `production_live=false` until the separately governed routing cutover
and authenticated acceptance have passed. This source preparation requires a
new immutable executor release because rc235 rejects production.

## GitHub merge-metadata incident recovery

Normal production image and application execution still requires GitHub to
report the exact source PR as merged. If GitHub has accepted the merge commit
on protected `main` but leaves the PR open, the executor may use a separate,
time-limited recovery only when the manifest explicitly opts in. The recovery
record must be present on protected central `main` and in the immutable QA
release selected by the current exact-head PR-QA run. The executor independently
checks the original PR head/base, signed merge commit's two parents and identical
reviewed tree, ancestry from current application `main`, active unchanged
rulesets, successful exact-head checks, the GitHub Support ticket and the
unedited owner comment bound to the record. The ordinary QA report, audited SQL
review, one-use execution approval, IAM trust and live health checks remain
required. An expired or revoked record fails closed. This path does not update
GitHub PR metadata, alter the source commit, or authorize a migration itself.

The record lives in `policy/fieldzilla-merge-metadata-recoveries.json`; use one
record per incident and retain it for audit after expiration. If GitHub repairs
the PR metadata before execution, omit the opt-in and use the normal merged-PR
path. Never recreate the merge commit merely to change GitHub's PR display.

PR #787 is the normal, mergeable caller after the #786 metadata incident. Its
source tree inherits migration `0075` unchanged from the signed #786 merge.
The exact PR #787 production path therefore checks that merge's parents and
reviewed tree, PR #787 ancestry and three changed caller files, the migration
bytes, a separately issued SQL record, the ordinary unrelaxed PR #787 QA report,
and the `0041+0074` to `0041+0075` transition. This binding never treats the
failed #786 QA rerun as a PASS or alters the migration or participant data.
