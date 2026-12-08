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

1. Verified off-host backup of the server and database.
2. Apply the four additive scripts `db/2026-27_{state_statecode,applicant_siblings_household,applicant_query,usergroup_seed}.sql`.
3. Make the tracked directories writable by the checkout owner (one was not on 8 December 2026).
4. In the document root, as the checkout owner: `git init`, `core.fileMode false`, fetch the release commit from a bundle, point `main` at it, `git checkout -f <sha> -- .`
5. Append to `.htaccess`:

       SetEnv VLSIPL_ENV_FILE /etc/vlsipl/vlsipl.env
       RedirectMatch 404 "^/(\.git|\.github|tests|db|docs|scripts)(/|$)"
       RedirectMatch 404 "^/(composer\.(json|lock)|\.env.*|\.gitignore|\.gitattributes)$"

6. Run the adapter's `preflight` and `healthy`; restore the saved files if either fails.

## Rehearsed on 8 December 2026

On the production host in a network namespace with no outbound route, with a private MySQL 5.7, a private Apache and synthetic data, at application commit `c24526a`: cutover, `preflight`, `healthy`, 47 of 47 application journeys, fetch, tampered artifact refused, backup, install, database change refused, a broken release detected by `healthy`, restore. The first run showed `healthy` passing on a broken release because of the PHP code cache; the 5-second wait fixed it.

Not rehearsed: OIDC, the SSM documents, S3, and real outside services.

## Still required before activation

All the activation requirements of the pilot page, and in particular:

- A persistent staging site with its own hostname, database and runtime user. The host gives no database administrator access to agents.
- Roles, SSM documents, artifact prefix, GitHub environments and repository variables.
- `development` and `staging` brought to the released content; they currently carry a different tree.
- Central release selection, organisation ruleset pin and a reinstalled approval app.
