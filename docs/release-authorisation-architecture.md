# Release authorisation: what needs a framework release and what does not

Status: proposal with a first implemented increment (this branch). Not adopted anywhere yet.
Scope of the code change: the FieldZilla production executors only (`scripts/fieldzilla-production/`).

## 1. The problem, measured (21 December 2026)

An ordinary application release (FieldZilla #1318: 9 files, 249 added lines, no migration, QA in
ordinary mode) could not be deployed without new central work. Verified on central `main`:

| Observation | Count |
|---|---|
| Central PRs merged since 30 November | 196, of which 80 are FieldZilla or framework-selection changes |
| Framework tags published | 581 (`pr-qa-v1-rc1` ... `rc581`; `rc583` exists on 21 Dec) |
| Distinct PR numbers hardcoded in the FieldZilla production executors | 46, in 46 conditionals and 55 SHA constants across 7 files |
| Per-PR IAM policy/trust templates in `iam/` | 59 |
| Per-PR test files | 76 |
| Jobs in the consumer `fieldzilla-production-hosting.yml` | 87, pinned to 47 different central tags |

Three mechanisms cause it:

1. **A record is demanded for every release.** `verify_issued_windows` requires a baseline record
   (a UUID row in `policy/pr-qa-policy.json`) even when the immutable QA report says
   "Baseline alignment mode was not requested". The row must also equal the copy bundled in the
   selected QA release, so every row means: central PR, new framework tag, selection PR, and a
   QA re-run (evidence is bound to the selected release).
2. **State is copied into code.** `CURRENT_PRODUCTION_REVISIONS` named an old database revision, so
   a migration-free release that bound the real revisions was not recognised. Every shipped
   migration needed a central code change and a new tag.
3. **History is code.** Each release added a `promotion_pr == N` branch, SHA constants and an IAM
   template. Nothing stops the next one.

## 2. Layers and who may change what

| Layer | Holds | Changes when | Needs a new framework release? |
|---|---|---|---|
| Central governance framework | PR-QA gates, architecture rules, executor code, schemas, maximum windows | A rule, gate or executable control genuinely changes | **Yes**, through the normal reviewed publication |
| Repository configuration | Approved per-repo profile, thresholds, required checks | The project's architecture or requirements change | Yes where it is bundled in the release (unchanged) |
| Release evidence | Exact commit, PR, base, QA report, digests, database revisions | Every release | **No**: produced by the pipeline and verified, never edited by hand |
| Release authorisation | Gate C merge, Gate D one-use approval, expiry, scope | Every release | **No**: owner approval bound to the exact manifest |
| Deployment executor | Verifies all of the above, executes, verifies health, recovers | Only with the framework | Yes (it is framework code) |

Rule of thumb: if only the commit, artifact, revision list or time window differs from last
time, no framework release is needed. If a gate, check or executable control differs, one is.

## 3. What this increment changes

For an **ordinary release** the executors no longer demand a centrally issued record. A release is
ordinary only when the immutable final QA report proves all of:

- exact repository, `source_sha` and `destination_sha` (already bound before);
- `overall_result` PASS, baseline alignment not requested and not authorised, no relaxed check;
- `migration_count == 0`, no workflow change, no governance file, no unsafe environment file.

Anything missing or unexpected fails closed and the old record requirement applies unchanged.
In addition, `issued_windows.verify_ordinary_release_window` requires the execution window to
be in the future and at most 24 hours (the cap a record carried), and the existing
`verify_no_changed_sql` still rejects any `.sql` or `apps/api/alembic/` change in the PR.

Database revisions are derived, not stored. `migration_graph.py` parses the Alembic files of the
exact reviewed source commit (literal `revision`/`down_revision`/`depends_on` only, bounded,
via the GitHub API) and computes the graph heads. `verify_database_transition` then requires:
`after` equals those heads; every `before` revision exists in that graph and the set has no
ancestor/descendant pair; and `before == after` only when nothing is pending. An ordinary
release additionally requires an empty pending set, so a "migration-free" candidate that
contains a new migration, a stale or unknown revision, or a divergent database state is rejected.
The caller's manifest values are therefore checked against the reviewed code, and the executor's
live `attest_database` still independently compares the real database before and after.
Migration-bearing releases keep their existing reviewed-chain, backup and recovery path; the
pending list returned here is the value to bind to that chain (not yet wired, see section 7).

A guard test (`NoNewPerPrHandlerTests`) freezes the 46 existing PR numbers. A new per-PR branch
fails the central test run.

## 4. Controls preserved (not touched)

| Control | Where it stays enforced |
|---|---|
| Saurabh Verma as sole approver; Gate C merge; CODEOWNERS and branch protection | GitHub rules; `verify_production_context` requires a merged Gate C PR whose head is the manifest source |
| Exact-head required checks | `verify_production_context`, `verify_image_context` |
| Immutable QA evidence from the activated release, detector log, digest | `verify_qa_policy_evidence` (unchanged) |
| Exact source/base binding | QA report binding checked before the ordinary proof is even computed |
| Gate D one-use approval bound to the manifest hash and expiry | `ApprovalReceipt` (unchanged) |
| Migration safety: SQL review, exact chain, snapshot, recovery | All paths for `before != after` or changed SQL are unchanged |
| Least-privilege IAM, tag-pinned trust | Unchanged (see section 6) |
| Fail closed | Every new branch raises on missing or malformed input |

## 5. Procedure removed, and why it adds no security

- **The per-release baseline record for an ordinary release.** It authorised a PR-QA size alignment.
  When QA did not use an alignment there is nothing to authorise; the exact-head binding and the
  24-hour window it also provided are now enforced directly, and the owner decision is Gate C and
  Gate D, which are untouched.
- **The revision constant.** It repeated a fact that the executor attests live anyway.
- **A new framework tag per authorisation.** Follows from the first point.

## 6. Not done here, needs a decision (do not infer approval)

1. **Per-release IAM values.** The deploy role's inline policy binds the source SHA (request tag and
   log-stream prefix), container instance, snapshot and digests per release, and the trust pins the
   workflow tag. That is a real defence in depth and a manual owner step per release. Keeping it is
   the safe default; a self-service renderer (`application_iam.deployment_policy` exists) that
   produces the exact diff for owner approval would remove the guesswork without relaxing it.
2. **Migration releases and baseline alignments** still use records bundled in a framework release.
   A separate design is needed before moving them (the bundle equality is deliberate: "no live main
   issuance is sufficient").
3. **The 87-job consumer workflow** and the 59 IAM templates. Consolidate only after adoption.

## 7. Acceptance scenarios

| Scenario | Expected | Evidence |
|---|---|---|
| Two successive routine releases | Same framework version, no record | `test_two_successive_routine_releases_use_the_same_policy_without_changes` |
| Ordinary application PR | CI/CD unchanged | Change confined to five FieldZilla workflows' scripts; no workflow edited |
| Database migration release | All safeguards enforced | `test_a_schema_change_is_not_a_sql_free_release`, `test_changed_sql_or_migration_in_the_pr_still_needs_exact_review`, existing migration-chain tests |
| Expired authorisation | Rejected | `test_expired_or_overlong_or_untimed_window_is_rejected`; existing record-expiry tests |
| Reused authorisation | Rejected | Existing `tests/test_production_approval_receipts.py`: `test_once_then_only_this_run_can_continue`, `test_workflow_rerun_cannot_reuse_an_old_approval`, `test_changed_receipt_or_duplicate_cannot_continue` (module unchanged) |
| Changed commit or artifact | Rejected | `test_changed_commit_is_rejected`; artifact digest checks unchanged |
| Unauthorised approver | Rejected | Existing `test_edited_comment_and_wrong_association_cannot_be_consumed`, `test_native_review_cannot_be_bypassed` (module unchanged) |
| Cross-repository | Rejected | `test_failed_report_or_other_repository_is_rejected` |
| Other repository, existing framework | Unchanged | Tags are immutable; no other workflow runs these scripts |
| Failed deployment | Existing recovery preserved | `application_recovery` and executor untouched |
| Genuine governance change | Normal reviewed framework publication | This PR itself is one |

Not tested here: an end-to-end production deploy through the executor (needs the pinned tag, the
consumer pin bump and the IAM trust change, all owner steps), and PR-QA of this change on central.

## 8. Adoption and rollback

- Merging changes nothing for any consumer: they run immutable tags. The change takes effect only
  when a new tag is cut, the FieldZilla consumer pins it, and the deploy role trust is moved to it.
- First validation case: FieldZilla's next ordinary release, after #1318.
- Other repositories: no action, no pin change, no workflow change.
- Rollback: re-pin FieldZilla (and its role trust) to the previous tag. Records still validate there.

## 10. Migration-bearing releases, isolation, IAM, approvals (this branch)
**Generic migration route** (`migration_release.py`, no central record, no per-migration tag).
The manifest's `review_authorizations.sql` is `chain:<sha256>`: the identity of the pending
chain derived from the live `before` revisions and the Alembic graph at the exact source commit
(per migration: revision, path, sha256). The chain is re-derived at execution and must equal the
identity. It is part of the manifest whose digest the Gate D approval receipt binds, so the
human approves the exact chain. Rejected: edit/rename/delete of an existing migration file;
a migration added by the PR that is not in the pending chain; a pending migration neither
added by the PR nor byte-identical on base; merges/depends_on in the pending set; more than 16;
QA migration count differing from migrations added; **any `DELETE FROM`** (data deletion keeps
the audited, item-by-item central review). This changes where the migration review is *recorded*
(approval receipt instead of a central row), not who must approve: **a decision for the approver.**
Backup, compatibility, recovery and live `attest_database` in the executor are unchanged.
The route is exercised by unit tests with injected readers; it has **not** run against a live
GitHub API or a real production manifest.

**Cycle detection** is Kahn's algorithm (the first version could never fire). Heads follow
Alembic exactly: only `down_revision` removes a head, `depends_on` does not. Verified against real
Alembic 1.20 on synthetic graphs and on the real FieldZilla tree at 624aa3fa (111 files, heads
`20260909_0041`, `20261221_0110`); a real `alembic upgrade heads` showed the same stored rows.

**Release isolation** (`candidate_scope.py`): see its docstring. Scope is derived from
base..source commits mapped to merged, approver-approved, QA-green PRs and must equal the
`Candidate-Scope:` line in the release PR body. Any commit change alters `source_sha` and so
voids exact-head approvals and the receipt. Tested with fakes only; **not wired into a
workflow**, and staging acceptance per candidate relies on the existing candidate-staging flow
(central #1037), which I did not re-verify here.

**Per-release IAM.** 29 of the per-PR IAM files are trust documents whose only change is the
`job_workflow_ref` tag; they disappear for routine releases because no new tag is cut. The
policy (`application_iam.deployment_policy`) is already generated from the manifest and its
per-release values (source-sha request tag, log-stream prefix, instance, snapshot, digests) are
the least-privilege boundary; making them static would broaden privileges, so they are kept.
The owner still applies IAM; nothing here automates or bypasses that.

**Approvals unchanged**: `tests/test_ordinary_evidence_does_not_replace_approval.py` shows the
record check runs before and in addition to the receipt, can neither grant nor skip it, and is
re-run before every consume.

## 11. Test environment
`test_release_loginsso` fails locally (31 errors, identical without this change) because
`release_aws.document` rejects the space in the My Passport temp path. The tests are not
weakened or skipped; they are validated by the GitHub-hosted `pr-qa` run on this PR, whose
workspace path has no space.

## 12. Risk classification, scope wiring, execution tests, IAM preparation
**Migration risk.** `alembic_risk.classify` follows the allow-list rule of `tools/adapters/sql_risk.py`
(the existing classifier for the PHP/SQL family; it cannot read Alembic Python). A migration is
*routine* only if `upgrade()` consists solely of: `create_table`; `create_index` on a table created
in the same migration; `add_column` that is nullable or has a server default and no key; RLS
enable/force, tenant policy, audit trigger and `GRANT SELECT/INSERT/UPDATE ... TO nidaan_app` on a
table created in the same migration; and the schema-readiness declaration with
`older_builds_work=True`. Everything else (drop, alter, data change, other grants, unresolved SQL,
rollback-incompatible declaration) is *enhanced*: the generic route refuses it and the existing
audited, item-by-item central review applies unchanged. On the real tree 27 of 111 migrations
classify routine and 84 enhanced, so the generic route is deliberately narrow; migrations 0105 and
0110 are routine and 0103/0104/0106-0109 are not.
Each chain item carries `risk` and the chain identity covers it, so the Gate D receipt binds: source
commit and base (manifest), database before/after (manifest), artifact digests (manifest), and per
migration revision, path, SHA-256 and risk tier (chain identity).

**Candidate scope wiring.** Both record-free routes now call `candidate_scope.verify_candidate_scope`
(`issued_windows.verify_independent_candidate`). The scope is the `Candidate-Scope:` line in the
sole approver's submitted APPROVED review of the release PR at its exact head, not the editable PR
description. Commits come from the compare API, each mapped through GitHub's commit-to-PR
association and checked to be an actual commit (or merge commit) of a merged member PR; members need
the approver's exact-head approval and a green `pr-qa / Pull Request Quality Assurance` check by
`github-actions`; files changed between base and source must be files changed by member PRs. Tests
cover two independent candidates, rebasing the second onto a new base after the first merges, an
unrelated feature, a revert/unexplained commit, a stray file, a changed head, a foreign commit.
Consequence for adoption: a release through these routes needs the approver's review to carry the
scope line.

**Execution paths** (`tests/test_release_execution_paths.py`): real authority checks + the runner's
`ContextBoundReceipt` and `execute_production` against a fake engine and receipt: approval consumed
once; replay rejected before any mutation; no approval blocks valid evidence; invalid evidence blocks
a valid approval; unrelated candidate rejected; database mismatch stops before start; migration
runs only after preparation and approval; migration failure stops before start and never restores
the database. This is **not** a run against real AWS or a real database; the engine's own behaviour
is covered by the existing executor tests, and nothing in this change was executed against a
non-production environment.

**IAM.** `iam_review.prepare` renders the exact per-release policy from the manifest, hashes it,
lists the changed statements against the currently attached policy and flags any widening (new
action, wildcard, new statement, lost condition). It never applies anything and holds no credentials.
