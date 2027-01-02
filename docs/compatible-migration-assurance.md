# Equivalent evidence for a compatible migration

R2 remains the default production certification route. An exact migration may
use `equivalent-postgres` only when a central protected PR adds one record to
`policy/compatible-migration-assurance.json`, a separate AI session reviews the
**final PR head**, and Saurabh accepts that review through the existing
authenticated GitHub comment flow. This is technical review evidence, not
production authorization. The record must be included in the immutable executor
release and remain unchanged on protected central `main` at execution time.

The record binds the product PR and release head, migration file/blob and
before/after ledger, running API and Worker digests, bounded command hash,
actual PostgreSQL source/runtime manifests, staging evidence, and review PR.
The two retained manifests are committed byte for byte under `docs/` and
rehashed by the executor. Every required check must be explicitly true and
`residual_risks` must be empty. Unknown, incomplete, stale, revoked or
conflicting evidence refuses; R1/local PostgreSQL evidence alone never passes.

The reviewer must establish each of these facts from the exact evidence:

1. Migration 0114 was run on real PostgreSQL with concurrent readers and
   writers; failures and inconclusive attempts remain visible.
2. The migration is non-destructive, the full Alembic ledger changes exactly
   as reviewed, and lock, statement and idle bounds are imposed by the pinned
   command and read back.
3. Running API and Worker builds remain compatible with the upgraded schema;
   new API/Admin artifacts, source, and regression evidence are bound to the
   release.
4. Staging acceptance covers authorization, tenant isolation, privacy, audit
   integrity and existing reporting without regression.
5. Recovery can redeploy the prior compatible image on schema 0114 without a
   destructive downgrade; the backup/recovery point and live health checks are
   current.

The sanitized review is posted on the central evidence PR as an unedited comment:

`SYNERGIE INDEPENDENT AI REVIEW pr=<PR> head=<40-hex SHA> reviewer=<Claude|Codex|ChatGPT|Dot> session=<session ID> verdict=PASS`

The review findings follow on the next line. After inspecting the original
review session and evidence, Saurabh personally posts the existing owner
acceptance comment, naming the implementer, distinct reviewer, session, review
comment ID, exact head and SHA-256 of the review comment body. The executor
expects this single-line owner comment on the same PR:

`SYNERGIE AI REVIEW ACCEPTED pr=<PR> head=<40-hex SHA> implementer=<Codex|Claude> reviewer=<Claude|Codex|ChatGPT|Dot> session=<session ID> review_comment_id=<ID> review_sha256=<64-hex SHA>`

The implementer and reviewer must differ. The executor
reads both GitHub comments and refuses missing, edited, duplicate, stale,
cross-PR, self-review or hash-mismatched evidence. It also rechecks PR-QA and
Architecture Governance at that head and the unchanged policy row on protected
main. Agents may prepare the comment text; they do not post owner approval.
Neither comment grants migration, image publication or production authority.

The production executor still verifies the live source tree, running image
digests, database identity and complete revision ledger before mutation. It
uses the pinned migration task, least-privilege IAM, bounded timeouts,
one-use approval, overlap health checks and post-migration Worker heartbeat.
An equivalent-evidence record does not authorize production execution or
replace Gate D.
