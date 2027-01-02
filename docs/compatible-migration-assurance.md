# Equivalent evidence for a compatible migration

R2 remains the default production certification route. An exact migration may
use `equivalent-postgres` only when a central protected PR adds one record to
`policy/compatible-migration-assurance.json` and an independent reviewer
approves the **final PR head** after inspecting the retained evidence and the
operational risks. The record must be included in the immutable executor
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

The production executor still verifies the live source tree, running image
digests, database identity and complete revision ledger before mutation. It
uses the pinned migration task, least-privilege IAM, bounded timeouts,
one-use approval, overlap health checks and post-migration Worker heartbeat.
An equivalent-evidence record does not authorize production execution or
replace Gate D.
