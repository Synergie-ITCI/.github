# VLS IPL onboarding to the four-stage release

**Status: not active.** The adapter, caller, role templates and registry entry exist. No AWS piece, GitHub environment, staging site or caller has been installed. How a release runs: [`four-stage-release-pilot.md`](four-stage-release-pilot.md).

## What differs from other applications

- PHP 7.0 on a shared host. The application tests run on 7.0.
- Database changes are not released by the pipeline: there is no migration ledger.
- Settings live outside the document root, named by `SetEnv VLSIPL_ENV_FILE` in the untracked `.htaccess`.
- Health also requires the scheduled-job guard and download guard to answer 403 and repository files not to be served, and waits 5 seconds for PHP's code cache.
- The repository is only part of the document root. Framework files, configuration, uploads and vendor assets stay untracked on the host.

## First cutover (once, supervised, outside the pipeline)

The live document root is not a Git checkout, so the pipeline cannot take the first release.

1. The owner has rotated the exposed SMS, Zoom, IDfy and WhatsApp credentials (shared with other applications on the host) and `/etc/vlsipl/vlsipl.env` holds the new values.
2. Verified off-host backup of the server and database, and a protected copy of the `Id` and `Password` columns of `Users` and `Interviewer`. The release upgrades password hashes at sign-in and the old code cannot read the new ones, so any rollback to the old code restores these columns.
3. Apply the four additive scripts `db/2026-27_{state_statecode,applicant_siblings_household,applicant_query,usergroup_seed}.sql`.
4. Make the tracked directories writable by the checkout owner (one was not on 8 December 2026).
5. In the document root, as the checkout owner: `git init`, `core.fileMode false`, fetch the release commit from a bundle, point `main` at it, `git checkout -f <sha> -- .`
6. Append to `.htaccess`:

       SetEnv VLSIPL_ENV_FILE /etc/vlsipl/vlsipl.env
       RedirectMatch 404 "^/(\.git|\.github|tests|db|docs|scripts)(/|$)"
       RedirectMatch 404 "^/(composer\.(json|lock)|\.env.*|\.gitignore|\.gitattributes)$"

7. Give `encryption_key` in the untracked `application/config/config.php` a new random value used by no other application. Sessions are signed cookies and the old value is shared with other applications. Everyone signs in again.
8. Run the adapter's `preflight` and `healthy`; restore the saved files if either fails.

## Rehearsed on 8 December 2026

On the production host in a network namespace with no outbound route, with a private MySQL 5.7, a private Apache and synthetic data, at application commit `c24526a`: cutover, `preflight`, `healthy`, 47 of 47 application journeys, fetch, tampered artifact refused, backup, install, database change refused, a broken release detected by `healthy`, restore. The first run showed `healthy` passing on a broken release because of the PHP code cache; the 5-second wait fixed it.

Not rehearsed: OIDC, the SSM documents, S3, and real outside services.

Steps 1, 2 and 7 were added after the rehearsal. At application commit `1de947f` the isolated journeys pass 52 of 52, including the sign-in protections.

## Still required before activation

All the activation requirements of the pilot page, and in particular:

- A decision on staging. The owner has ruled out a staging server, but the engine refuses a production release without a healthy staging deployment unless a signed Executive Override waives it.
- Roles, SSM documents, artifact prefix, GitHub environments and repository variables.
- `development` and `staging` brought to the released content; they currently carry a different tree.
- Central release selection, organisation ruleset pin and a reinstalled approval app.
