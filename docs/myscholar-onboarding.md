# MyScholar onboarding to the four-stage release

**Status: not active until the one-time preparation below is done.** The adapter, caller, role templates and registry entry exist. Nothing here grants authority. How a release runs: [`four-stage-release-pilot.md`](four-stage-release-pilot.md).

**MyScholar has no staging server** and its production document root is **not a Git checkout**. A push to `staging` builds one archive from the commit, rehearses its database change in CI on a throwaway MySQL 5.7.42 loaded from the production schema, and stores it. Production unpacks exactly those bytes after a signed authorization.

## What the archive is

- The tracked application files production serves: `application/`, `api/`, `assets/`, `system/`, and the root entry points. Tests, `database/`, `deploy/`, `.github/` and documents are not shipped.
- It **adds or replaces files and never deletes**. Production keeps files the repository does not track (images, uploads, `mediaupload/`, `html/`).
- Never written, never removed: `application/config/`, `application/logs/`, `application/cache/`, `assets/uploads/`, `mediaupload/`, `html/`, `.env`.
- Built reproducibly (`git cat-file`, fixed timestamps), so the same commit gives the same SHA-256. A `manifest.json` lists every file's SHA-256 and mode; the host refuses any difference, any path outside the release area, any link and any extra entry.

## Migrations

Only the eight reviewed files can run, in this order, each once (`database/MIGRATION_SAFETY.md` at 5dbd014): `2026_11_25_applicant_consent`, `2026_12_01_sso_used_tokens`, `2026_12_15_applicant_consent_record`, `2026_12_15_applicant_fees_paid`, `2026_12_15_applicant_hcl_staff_details`, `2026_12_15_raise_query`, `2026_12_15_widen_received_years`, `2026_12_22_sso_settings`. Their names and SHA-256 values are pinned in `myscholar.py` and `myscholar.sh`. **The file copied from Shiksha (`2026_10_27_application_form_2026_27`) is pinned as excluded and is never run.** Any other file in `database/migrations/`, or a changed pinned file, stops the release.

The host has no migration table, and none is created. Each run is recorded in `<work dir>/migrations.ledger`. `preflight` compares that ledger with the live schema for every migration: a recorded one must show its change, an unrecorded one must be in its before state. A half-done or hand-made change stops the release.

## Rehearsal (what CI proves)

`myscholar_rehearsal.py` loads `policy/myscholar-rehearsal/schema-snapshot.sql` (the production structure, 62 tables, no rows, exported 17 December 2026, fingerprint pinned) into MySQL 5.7.42 pinned by digest in strict mode, adds synthetic rows, then runs the real `myscholar.sh`: preflight, fetch, backup, install of all eight, a repeat install, health, restore. It checks that nothing was removed or narrowed, new columns accept the previous code's writes, earlier rows and the widened column's value are unchanged, and the restore returns every replaced file (except the login model) and leaves the schema.

**What is not rehearsed:** the bytes running before this pipeline. The base commit `55762ed` is rebuilt from source as a stand-in; the host's own saved copies are what rollback restores. The OIDC roles, SSM document, S3, and Apache are first exercised in production.

## Configuration

The release never changes configuration. The new code reads settings from `<docroot>/.env` (names in `REQUIRED_SETTINGS` in `myscholar.sh`), which production did not have: the earlier code carried them in files. `preflight` refuses to continue unless `.env` exists, is not readable by everyone, has every required name set, says `APP_ENV=production`, and is **not served over the web**. It names a missing key, never a value.

## Code rollback

Restores the files the release replaced from copies saved on the host before it wrote, removes files it added, and records the previous commit. **It keeps `application/models/loginmodel.php`**: the new model accepts old MD5 and new `password_hash()` values; the previous one only MD5, so accounts already upgraded would be locked out. The schema is never reversed (`database/rollback/README.md`).

## Host preparation (once, separately approved)

1. Work directory `/var/lib/synergie-release-myscholar`, owned by `www-data`, mode 700.
2. A baseline copy of the current code (everything the first release will replace) under it, for the record.
3. `live.sha` containing `bootstrap_live_sha` (`3b5eacdb2b1351df07363df523fa1878efec634b`): a label for the unmanaged code, since `live` must name a real commit.
4. The `.env` described above, created from the values production already uses, mode 640 `www-data`.
5. An Apache rule so `.env` is never served.

## AWS pieces

Each is created only after the owner approves its exact text.

| Piece | Source |
|---|---|
| Upload-only role for the storing job | `iam/synergie-release-myscholar-staging-*.template.json` |
| Production role | `iam/synergie-release-myscholar-production-*.template.json` |
| Fixed SSM document `Synergie-Release-Myscholar-Production` | below |
| Artifact and backup prefix `applications/myscholar` | the existing private backup bucket |
| GitHub environments `myscholar-staging` (branch `staging`) and `myscholar-production` (branch `main`), and the `RELEASE_*` repository variables | repository settings |

```
python3 tools/release_aws.py --adapter myscholar --environment production --owner www-data \
  --app-dir /var/www/myscholar.synergieinsights.in/public_html \
  --log-dir /var/www/myscholar.synergieinsights.in/public_html/application/logs \
  --health-url https://myscholar.synergieinsights.in/ --work-dir /var/lib/synergie-release-myscholar
```

`RELEASE_PRODUCTION_TARGET` names the region, bucket, prefix, node and document. `RELEASE_STAGING_TARGET` names the same region, bucket and prefix with `"node":"none","document":"none"`.

## Release notes

- Promote through a `staging -> main` pull request at the candidate commit.
- The backup bucket expires objects: a release whose archive has expired is built again from a new commit.
- The off-host backup is written through a short-lived URL the workflow creates, so the host's own role needs no bucket access.
