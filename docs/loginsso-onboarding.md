# LoginSSO onboarding to the four-stage release

**Status: not active.** The adapter, caller, role templates and registry entry exist. No AWS piece, server file, GitHub environment or caller has been installed, the production schema snapshot has not been exported, and nothing here grants authority. How a release runs: [`four-stage-release-pilot.md`](four-stage-release-pilot.md).

**LoginSSO has no staging server** (CEO's decision, 12 December 2026): a direct release to production, with the database change rehearsed in CI first. There is no staging instance, staging SSM document or staging deployment role.

## What happens on a push to `staging`

1. **Rehearsal job.** No environment, no `id-token`, no AWS credentials (the tool refuses to run if it finds any). It builds the image once from committed files, then rehearses that bundle with the production host script on a throwaway MySQL 5.7.42 pinned by digest.
2. **Storing job.** It takes the rehearsed bytes, checks the rehearsal record against the commit, the bundle's SHA-256 and the migration names and file hashes, and uploads the bundle with a role that can only `s3:PutObject` under `releases/`. No server is contacted.
3. **Production.** Unchanged: signed approval, required checks, health check, automatic code rollback.

Nothing is stored if any rehearsal step fails:

| Step | What must hold |
|---|---|
| Load the schema snapshot and the pinned synthetic rows | The loaded schema has the fingerprint taken from production |
| Install with `loginsso.sh` | The three June migrations are recorded without running; each other migration runs on its own; nothing is left unrecorded |
| Compare schema before and after | Only additions: nothing removed or changed; no new column, unique index, constraint or trigger that could reject what the previous code writes (a new unique index must hold a new column the old code leaves NULL); no new `RESTRICT` or `NO ACTION` foreign key to an earlier table |
| Compare the earlier rows | Count and checksum of the earlier columns of every earlier table are unchanged |
| Data-dependent steps | `users.blocked_at` gets its June index; the hand-registered project gets its audit row |
| New release | The sign-in page answers, no fatal error, the application reads and writes through its own models; a row written with only the old columns is accepted |
| Code rollback | The previous release is restored over the migrated database and is healthy; a deactivated account is blocked |

**What the rollback step does and does not prove.** The image running before the first release (`91ddb83`) was built by hand on the host. The rehearsal job has no AWS access, so it cannot read the preserved copy, and a rebuild would not be the same bytes. **Rollback to that image is not rehearsed.** The restore steps are run with a stand-in made from the new image, and compatibility of the old code rests on the schema rules above. From the second release on, the previous commit is rebuilt from source and run on the migrated schema; that is still not the running bytes. The record says which applies, and the approval window shows it.

The record (`rehearsal` in the deployment record) binds the commit, the base commit, the bundle SHA-256, the snapshot SHA-256, the MySQL digest and every migration name and file SHA-256. Production counts only a passed rehearsal of exactly the approved bytes, and refuses when the running commit is not the one the rehearsal was made against. Running a job again keeps the release already stored for that commit, so it cannot replace or hide what is waiting for approval. A rehearsal waived by a signed Executive Override is still subject to the schema check on the host.

## The rehearsal inputs

The synthetic rows (`seed.sql`), the old-code write (`old-write.sql`) and the application probe (`probe.php`) name the schema, so they live in the private LoginSSO repository under `database/release/rehearsal/`, not here. Their SHA-256 values are pinned in `loginsso.py`: absent or changed files stop the rehearsal, and changing one needs a central review. The host script and checks here still name the few tables and columns they act on.

## The production schema snapshot

- **Path:** `database/release/schema-snapshot.sql` in the private LoginSSO repository. Never in this repository. It is left out of the image.
- **Format:** first line `-- loginsso-schema-snapshot v1`; then header lines `fingerprint`, `exported_at`, `server_version` (5.7.42), `database_charset`, `database_collation`, `sql_mode`, `explicit_defaults_for_timestamp`, each `-- key: value`; then a structure-only dump and the rows of `migrations`. The file is split into statements as the client would split it: each must be structure, a session setting or a `migrations` insert of plain values. Other data statements wherever they start, comments after the header, a definer or a `USE` statement are refused.
- **Fingerprint:** SHA-256 of the sorted result of the schema queries in `loginsso.sh` (database defaults, tables, columns, indexes, foreign keys, triggers, routines and recorded migration names).
- **Export:** by the reviewed read-only script, run on the production host with the owner's approval.
- **Fails closed:** without the file nothing is built. Production compares the live fingerprint when it fetches the release, before the merge and before the approval is used, and again under the lock before installing.
- **Export again after every release that runs a migration**, and after any hand-made schema change. Until then the next release is refused. A production run that rolled back after migrating also needs a new snapshot, a new commit and a new approval.

## What differs from other applications

- **One image, built once.** The bundle holds the image labelled with its commit, the compose file, the migration list and the snapshot fingerprint. The host never builds, so a change to `composer` or `package` files is releasable.
- The build refuses tracked settings files, settings files inside the image, base images not pinned by digest, and a `docker-compose.yml` other than the reviewed one. Changing the compose file needs a central change to `COMPOSE_SHA256`.
- `live` is the commit label of the running image, not the checkout.
- **Database changes are measured from production** (`disclose_from_live`), because `main` can already contain the candidate. The base is the commit of the last successful production record, or `bootstrap_live_sha` when there is none. Production refuses when the live commit differs from that base, unless the owner signed the existing `unrecorded-live` waiver.
- **Three June 2026 migrations are recorded without running**, because their schema already exists. They are pinned by name and file SHA-256 in `loginsso.py` and `loginsso.sh`, and are recorded only if their column or table exists.
- Every other migration is disclosed as possibly irreversible, so the signed approval accepts that. An undisclosed pending one stops the release. A migration that removes or changes existing schema fails the rehearsal; releasing one needs a central change.
- **Configuration is not changed by a release.** It is a separate, separately approved step. `preflight` refuses to continue until the settings file has mode 600 and the required values; it names a key, never a value.
- A restore to a release that predates account deactivation first turns deactivated accounts into blocked ones. It skips this when the column does not exist, and repeating it is harmless.

## AWS pieces

Each is created only after the owner approves its exact text.

| Piece | Source |
|---|---|
| Upload-only role, assumed by the storing job: `s3:PutObject` on `applications/loginsso/releases/*` and nothing else | `iam/synergie-release-loginsso-staging-*.template.json` (named for the `loginsso-staging` GitHub environment, as for VLS IPL) |
| Production role | `iam/synergie-release-loginsso-production-*.template.json` |
| One fixed SSM document, `Synergie-Release-Loginsso-Production` | the command below |
| Artifact and backup prefix `applications/loginsso` | the existing private, versioned backup bucket |
| Lifecycle rule and bucket policy statement for that prefix | as in the pilot page, naming these two roles |
| Retained-copy bucket `synergie-release-retained-<ACCOUNT>-ap-south-1`: **Object Lock enabled at creation**, public access blocked, versioned, encrypted, TLS only, **no lifecycle rule**, no release or instance role granted access | a new bucket, for copies that must not expire |
| GitHub environments `loginsso-staging` (branch `staging`) and `loginsso-production` (branch `main`) | repository settings |
| The `RELEASE_*` variables the caller names, as **repository** variables | repository settings; the calling job cannot read environment variables |

```
python3 tools/release_aws.py --adapter loginsso --environment production --owner ubuntu \
  --app-dir /home/ubuntu/LoginSSO --log-dir /home/ubuntu/LoginSSO/storage/logs \
  --health-url http://127.0.0.1:8001/login --work-dir /var/lib/synergie-release/loginsso
```

`<CENTRAL_COMMIT>` is the central release LoginSSO's PR-QA selects; the caller pins the same commit. `RELEASE_PRODUCTION_TARGET` names the region, bucket, prefix, node and document, as for Saksham. `RELEASE_STAGING_TARGET` names the same region, bucket and prefix with `"node":"none","document":"none"`; `RELEASE_STAGING_URL` is not used.

## One-time preparation

1. Create the work directory on the production host, owned by the user who runs Docker.
2. The running image was built on the host and has no commit label. **Before copying it anywhere, check that it holds no secret.** Its build copied the whole checkout directory and its ignore rules excluded settings files only at the top level. Every layer is inspected; a file that is or could be a secret or production data stops the copy.
3. Copy it to the retained bucket, not the backup bucket, which expires objects. Read the stored version back, compare its SHA-256, and put a legal hold on that version. Only then write one line to `<work directory>/unlabelled-image`: the image ID, the commit, and the SHA-256 of the saved copy. Without that line `live` fails and nothing is released, so an unverified copy never enables a release.
4. Apply the approved configuration change as its own step, recreate the container on the current image, and verify it.
5. Export the schema snapshot and commit it to LoginSSO with the rehearsal inputs.

## Before the first production approval

- **Restore proof**, outside the pipeline: an operator restores a production dump into a scratch database on the production database server, compares tables and row counts, and drops it.
- The approval window shows commit subjects, migration names and the rehearsal's rollback statement only. The request to the owner must itself state the rollback consequences in the application's runbook (section 7), including those of an automatic rollback, the project-by-project readiness of receiving applications, and that the three June migrations are recorded, not run.
- **What has no rehearsal without staging:** the OIDC roles, the SSM document, S3, the production Docker and MySQL client versions, a real Microsoft sign-in and administrator step-up, and Launch as against a receiving application. A healthy sign-in page does not prove any of these. They are first exercised in production.

## Release notes

- Promote through a `staging -> main` pull request at the candidate commit, so the required checks exist on that exact commit.
- Rollback restores the previous image, compose file and settings copy saved by the release. Migrations are never reversed and the database is never restored automatically.
- The server checkout no longer shows what is running, and nothing must be built on the host.
- **What rollback needs is on the host only:** the saved compose file and settings copy under the work directory and the `loginsso-app:rollback-*` image. No restore reads from S3, so an expired object cannot stop one.
- **The backup bucket expires objects.** Its catch-all rule removes everything, including `releases/`, after 45 days. A release whose bundle has expired is refused before production changes; push a new commit to build it again. The image built before this pipeline cannot be rebuilt exactly, so its off-host copy lives in the retained bucket and is deleted only with the owner's separate approval, not before the first release has been stable for 14 days.
- **After each production release,** the operator copies that release's bundle from `applications/loginsso/releases/<commit>/` to `loginsso/<commit>/` in the retained bucket.
- Old images are not pruned automatically. Keep the three newest `loginsso-app:rollback-*` tags; remove older rollback tags and old `loginsso-release:*` tags by exact name, never by a global prune.
- A commit that is already running is not installed again from a new build.
